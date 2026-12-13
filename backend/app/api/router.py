"""All versioned routes. Every one of them needs a signed-in person."""

from fastapi import APIRouter

from app.api.v1.admin import members
from app.api.v1.me import routes as me

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(me.router)
api_router.include_router(members.router)
