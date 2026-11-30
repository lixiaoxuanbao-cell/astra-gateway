from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.models.bot import Bot

router = APIRouter(prefix="/bots", tags=["Bots"])


class BotCreate(BaseModel):
    name: str
    channel_name: str
    app_id: str
    app_secret: str
    description: Optional[str] = None
    connection_type: str = "websocket"
    direction: str = "both"


class BotResponse(BaseModel):
    bot_id: str
    name: str
    channel_name: str
    status: str

    class Config:
        orm_mode = True


def verify_token(
    request: Request,
    x_consumer_id: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    if not x_consumer_id or not authorization:
        raise HTTPException(
            status_code=401,
            detail="X-Consumer-ID and Authorization headers are required",
        )
    from src.core.database import get_db_session
    from src.core.registry import ConsumerRegistry

    with get_db_session() as db:
        registry = ConsumerRegistry(db)
        token = authorization
        if authorization.startswith("Bearer "):
            token = authorization[7:]
        consumer = registry.authenticate_consumer(x_consumer_id, token)
        if not consumer:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        return consumer


@router.post("", response_model=BotResponse)
def create_bot(
    bot_in: BotCreate, consumer=Depends(verify_token), db: Session = Depends(get_db)
):
    bot = Bot(
        name=bot_in.name,
        channel_name=bot_in.channel_name,
        app_id=bot_in.app_id,
        description=bot_in.description,
        connection_type=bot_in.connection_type,
        direction=bot_in.direction,
        owner_consumer_id=consumer.consumer_id,
        created_by=consumer.consumer_id,
    )
    bot.set_app_secret(bot_in.app_secret)
    db.add(bot)
    db.commit()
    db.refresh(bot)
    return bot


@router.get("", response_model=List[BotResponse])
def list_bots(consumer=Depends(verify_token), db: Session = Depends(get_db)):
    return db.query(Bot).filter(Bot.status == "active").all()


@router.get("/{bot_id}", response_model=BotResponse)
def get_bot(bot_id: str, consumer=Depends(verify_token), db: Session = Depends(get_db)):
    bot = db.query(Bot).filter(Bot.bot_id == bot_id, Bot.status == "active").first()
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    return bot


@router.delete("/{bot_id}")
def delete_bot(
    bot_id: str, consumer=Depends(verify_token), db: Session = Depends(get_db)
):
    bot = db.query(Bot).filter(Bot.bot_id == bot_id, Bot.status == "active").first()
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    bot.status = "inactive"
    db.commit()
    return {"status": "success"}
