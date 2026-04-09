from fastapi import FastAPI, Request, HTTPException, Depends, status
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import create_engine, Column, Integer, String, DateTime, desc, func
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from datetime import datetime, timezone
from pydantic import BaseModel, field_validator, Field
from better_profanity import profanity
import os
import re
import secrets
import logging
from dotenv import load_dotenv
import qrcode
from io import BytesIO

logger = logging.getLogger(__name__)

# Load environment variables
load_dotenv()
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")
HOSTNAME = os.getenv("HOSTNAME", "localhost")

# Configure profanity filter
profanity.load_censor_words()

app = FastAPI()

# Mount static files directory
app.mount("/static", StaticFiles(directory="static"), name="static")

# Configure templates
templates = Jinja2Templates(directory="templates")

security = HTTPBasic()

# Database setup
SQLALCHEMY_DATABASE_URL = os.getenv("SQLALCHEMY_DATABASE_URL", "sqlite:///./data/highscores.db")
os.makedirs("data", exist_ok=True)
engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
# Fix: migrate from deprecated declarative_base() to DeclarativeBase (SQLAlchemy 2.0+)
class Base(DeclarativeBase):
    pass

def verify_admin(credentials: HTTPBasicCredentials = Depends(security)):
    correct_username = secrets.compare_digest(
        credentials.username, 
        os.getenv("ADMIN_USERNAME", "admin")
    )
    correct_password = secrets.compare_digest(
        credentials.password, 
        os.getenv("ADMIN_PASSWORD", "pinbot")
    )
    
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=401,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials

class HighScore(Base):
    __tablename__ = "high_score"
    id = Column(Integer, primary_key=True, index=True)
    # Fix: add indexes on name and score for query performance
    name = Column(String(50), index=True)
    score = Column(Integer, index=True)
    # Fix: datetime.utcnow is deprecated in Python 3.12+, use timezone-aware UTC
    date = Column(DateTime, default=lambda: datetime.now(timezone.utc))

Base.metadata.create_all(bind=engine)

class ScoreCreate(BaseModel):
    name: str
    score: int
    # Fix: datetime.utcnow() was evaluated once at class definition time, so all scores
    # got the same timestamp (server start time). Use default_factory for per-instance defaults.
    # Also fix deprecated utcnow() → timezone-aware UTC.
    submission_time: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    # Fix: @validator is deprecated in Pydantic v2, use @field_validator
    @field_validator('name')
    @classmethod
    def name_must_be_clean(cls, v):
        if profanity.contains_profanity(v):
            raise ValueError('Player name contains inappropriate language')

        if len(v) > 20:
            raise ValueError('Player name must be 20 characters or less')

        if not re.match(r'^[a-zA-Z0-9_\- ]+$', v):
            raise ValueError('Player name can only contain letters, numbers, spaces, underscores, and hyphens')

        return v

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html")

@app.get("/player/{name}", response_class=HTMLResponse)
async def player_scores(request: Request, name: str):
    return templates.TemplateResponse(request, "player.html", {"player_name": name})

@app.get("/api/scores")
def get_scores():
    # Fix: use try/finally to prevent DB session leak on query errors
    db = SessionLocal()
    try:
        subquery = (
            db.query(
                HighScore.name,
                func.max(HighScore.score).label('max_score')
            )
            .group_by(HighScore.name)
            .subquery()
        )

        scores = (
            db.query(HighScore)
            .join(
                subquery,
                (HighScore.name == subquery.c.name) &
                (HighScore.score == subquery.c.max_score)
            )
            .order_by(desc(HighScore.score))
            .limit(10)
            .all()
        )

        return [{
            'name': score.name,
            'score': score.score,
            'date': score.date.strftime('%Y-%m-%d %H:%M:%S')
        } for score in scores]
    finally:
        db.close()

@app.get("/api/player/{name}/scores")
def get_player_scores(name: str):
    db = SessionLocal()
    try:
        # Get all scores to calculate percentiles
        all_scores = db.query(HighScore.score).all()
        all_scores = [score[0] for score in all_scores]
        
        # Get player's scores with daily averages
        player_scores = (
            db.query(HighScore)
            .filter(HighScore.name == name)
            .order_by(desc(HighScore.score))
            .all()
        )
        
        if not player_scores:
            raise HTTPException(status_code=404, detail="Player not found")
        
        # Calculate daily averages
        daily_averages = {}
        all_scores_by_date = db.query(
            func.date(HighScore.date).label('date'),
            func.avg(HighScore.score).label('avg_score')
        ).group_by(func.date(HighScore.date)).all()
        
        for date, avg in all_scores_by_date:
            daily_averages[str(date)] = round(avg)
        
        # Prepare response with percentiles and daily averages
        scores_data = []
        for score in player_scores:
            score_date = score.date.date()
            percentile = (sum(1 for s in all_scores if s < score.score) / len(all_scores)) * 100
            
            scores_data.append({
                'score': score.score,
                'date': score.date.strftime('%Y-%m-%d %H:%M:%S'),
                'percentile': round(percentile, 1),
                'daily_average': daily_averages.get(str(score_date), 0)
            })
        
        # Calculate average score
        average_score = sum(score.score for score in player_scores) / len(player_scores)
        
        return {
            'name': name,
            'scores': scores_data,
            'average_score': round(average_score)
        }
    finally:
        db.close()

@app.post("/api/scores")
def add_score(score: ScoreCreate):
    if profanity.contains_profanity(score.name):
        raise HTTPException(
            status_code=400,
            detail={"message": "Please choose a nicer username!", "error_type": "profanity"}
        )

    # Fix: use try/finally to prevent DB session leak on commit/refresh errors
    db = SessionLocal()
    try:
        db_score = HighScore(
            name=score.name,
            score=score.score,
            date=score.submission_time
        )
        db.add(db_score)
        db.commit()
        db.refresh(db_score)
        return {"message": "Score added successfully"}
    finally:
        db.close()

@app.get("/add", response_class=HTMLResponse)
async def add_score_page(request: Request):
    return templates.TemplateResponse(request, "add.html")

@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, credentials: HTTPBasicCredentials = Depends(verify_admin)):
    db = SessionLocal()
    players = db.query(HighScore.name).distinct().all()
    players = [player[0] for player in players]
    db.close()
    return templates.TemplateResponse(request, "admin.html", {
        "players": players
    })

@app.delete("/api/admin/player/{name}")
async def delete_player(name: str, credentials: HTTPBasicCredentials = Depends(verify_admin)):
    db = SessionLocal()
    try:
        deleted = db.query(HighScore).filter(HighScore.name == name).delete()
        if not deleted:
            raise HTTPException(status_code=404, detail="Player not found")
        db.commit()
        # Fix: add audit logging for admin deletions
        logger.info("Admin '%s' deleted player '%s' (%d scores removed)",
                     credentials.username, name, deleted)
        return {"message": f"Player {name} and all their scores have been deleted"}
    finally:
        db.close()

@app.get("/logout")
async def logout():
    response = RedirectResponse(url="/")
    response.headers["WWW-Authenticate"] = "Basic"
    response.status_code = 401
    return response

@app.get("/qr")
async def get_qr(request: Request):
    base_url = str(request.base_url).rstrip("/")

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=4,
    )
    qr.add_data(f"{base_url}/add")
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    
    # Save to bytes
    img_byte_arr = BytesIO()
    img.save(img_byte_arr, format='PNG')
    img_byte_arr.seek(0)
    
    return StreamingResponse(img_byte_arr, media_type="image/png")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
