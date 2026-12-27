"""All versioned routes. Every one of them needs a signed-in person."""

from fastapi import APIRouter

from app.api.v1.admin import complaints as admin_complaints
from app.api.v1.admin import emails, members, operations, queries
from app.api.v1.complaints import routes as complaints
from app.api.v1.conversations import routes as conversations
from app.api.v1.errors import ERROR_RESPONSES
from app.api.v1.files import routes as files
from app.api.v1.information_requests import routes as information_requests
from app.api.v1.knowledge import routes as knowledge
from app.api.v1.me import routes as me
from app.api.v1.notifications import routes as notifications
from app.api.v1.reviews import routes as reviews
from app.api.v1.setup import catalogs, customers, imports, invitations, technicians
from app.api.v1.work_orders import routes as work_orders

api_router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)
api_router.include_router(me.router)
api_router.include_router(members.router)
api_router.include_router(queries.router)
api_router.include_router(queries.recommendations_router)
api_router.include_router(admin_complaints.router)
api_router.include_router(operations.router)
api_router.include_router(complaints.router)
api_router.include_router(reviews.router)
api_router.include_router(work_orders.router)
api_router.include_router(work_orders.schedule_router)
api_router.include_router(information_requests.router)
api_router.include_router(files.router)
api_router.include_router(notifications.router)
api_router.include_router(emails.router)
api_router.include_router(conversations.router)
api_router.include_router(catalogs.router)
api_router.include_router(technicians.router)
api_router.include_router(technicians.own_router)
api_router.include_router(customers.router)
api_router.include_router(invitations.router)
api_router.include_router(imports.router)
api_router.include_router(knowledge.router)
api_router.include_router(knowledge.search_router)
api_router.include_router(knowledge.operations_router)
