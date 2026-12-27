import uuid

from fastapi import APIRouter

from app.core.http import AdminContext, OwnerContext
from app.modules.nodes.schemas import HandleView, NodeRegistration, NodeView, OwnNodeView

router = APIRouter(tags=["Data-owner nodes"])


@router.get("/nodes/mine", summary="List the nodes assigned to the caller")
def own_nodes(context: OwnerContext) -> list[OwnNodeView]:
    return [OwnNodeView.model_validate(node) for node in context.services.nodes.own()]


@router.get("/nodes/{node_id}/datasets", summary="List the dataset files on an own node")
def node_datasets(node_id: uuid.UUID, context: OwnerContext) -> list[HandleView]:
    nodes = context.services.nodes
    facts = nodes.handles(nodes.get_own(node_id))
    return [HandleView.model_validate(item) for item in facts]


@router.get("/admin/nodes", summary="List every node")
def all_nodes(context: AdminContext) -> list[NodeView]:
    nodes = context.services.nodes
    return [nodes.describe(node) for node in nodes.all()]


@router.post("/admin/nodes", status_code=201, summary="Register and test a node")
def register_node(form: NodeRegistration, context: AdminContext) -> NodeView:
    nodes = context.services.nodes
    return nodes.describe(nodes.register(form))


@router.post("/admin/nodes/{node_id}/check", summary="Test a node now")
def check_node(node_id: uuid.UUID, context: AdminContext) -> NodeView:
    nodes = context.services.nodes
    node = nodes.get(node_id)
    nodes.check(node)
    return nodes.describe(node)


@router.post("/admin/nodes/{node_id}/deactivate", summary="Deactivate a node")
def deactivate_node(node_id: uuid.UUID, context: AdminContext) -> NodeView:
    nodes = context.services.nodes
    return nodes.describe(nodes.deactivate(node_id))
