import uuid

from sqlalchemy import or_, select

from app.core.context import Context
from app.core.errors import Conflict, NotFound, UpstreamUnavailable, field_error
from app.core.states import NodeState, Role, move
from app.integrations.nodes import DatasetFacts, NodeAddress, NodeRefused, NodeUnreachable
from app.modules.audit.actions import Action
from app.modules.nodes.models import OwnerNode
from app.modules.nodes.schemas import NodeRegistration, NodeView


class NodeService:
    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    # Administration

    def register(self, form: NodeRegistration) -> OwnerNode:
        """Save a node for one owner and test it at once (FR-114)."""
        services = self._context.services
        if form.base_url.startswith("http://") and not self._context.settings.allow_insecure_http:
            raise field_error("baseUrl", "Use an https address.")
        owner = services.accounts.find_by_pseudonym(form.owner_pseudonym.strip().upper())
        if owner is None or owner.role is not Role.OWNER:
            raise field_error("ownerPseudonym", "No Dataset Owner has this pseudonym.")
        taken = select(OwnerNode).where(
            or_(OwnerNode.name == form.name, OwnerNode.base_url == form.base_url)
        )
        if self._session.scalar(taken):
            raise Conflict("A node with this name or address already exists.", code="node_taken")
        node = OwnerNode(
            id=uuid.uuid4(),
            name=form.name,
            base_url=form.base_url,
            api_key_encrypted=self._context.container.secret_box.seal(
                form.api_key.get_secret_value()
            ),
            owner_id=owner.id,
            state=NodeState.UNREACHABLE,
            created_at=self._context.now,
        )
        self._session.add(node)
        self._session.flush()
        self.check(node)
        services.audit.record(Action.NODE_REGISTER, target=node.name, nodeId=str(node.id))
        return node

    def deactivate(self, node_id: uuid.UUID) -> OwnerNode:
        node = self.get(node_id)
        if node.is_deactivated:
            raise Conflict("This node is already deactivated.", code="already_deactivated")
        move(node, NodeState.DEACTIVATED)
        self._context.services.audit.record(
            Action.NODE_DEACTIVATE, target=node.name, nodeId=str(node.id)
        )
        return node

    def check(self, node: OwnerNode) -> bool:
        """Call GET /health and store the outcome. Deactivated nodes are not checked."""
        if node.is_deactivated:
            return False
        node.last_checked_at = self._context.now
        try:
            health = self._context.container.nodes.health(self.address(node))
        except NodeUnreachable as error:
            return self._unreachable(node, f"The node did not respond ({error})")
        except NodeRefused:
            return self._unreachable(node, "The node refused the API key")
        if node.agent_id is None and self._is_known_agent(health.node_id):
            return self._unreachable(node, "This node is already registered under another name")
        if node.agent_id not in (None, health.node_id):
            return self._unreachable(node, "Another node answers at this address")
        move(node, NodeState.REACHABLE)
        node.last_error = None
        node.agent_id = health.node_id
        node.agent_version = health.agent_version
        node.free_disk_bytes = health.free_disk_bytes
        return True

    @staticmethod
    def _unreachable(node: OwnerNode, reason: str) -> bool:
        move(node, NodeState.UNREACHABLE)
        node.last_error = reason
        return False

    def _is_known_agent(self, agent_id: str) -> bool:
        query = select(OwnerNode.id).where(OwnerNode.agent_id == agent_id)
        return self._session.scalar(query) is not None

    def all(self) -> list[OwnerNode]:
        return list(self._session.scalars(select(OwnerNode).order_by(OwnerNode.name)))

    def describe(self, node: OwnerNode) -> NodeView:
        return NodeView(
            id=node.id,
            name=node.name,
            base_url=node.base_url,
            owner_pseudonym=self._context.services.accounts.pseudonym(node.owner_id),
            state=node.state,
            last_checked_at=node.last_checked_at,
            last_error=node.last_error,
            agent_version=node.agent_version,
            free_disk_bytes=node.free_disk_bytes,
        )

    # Used by owners and by other features

    def get(self, node_id: uuid.UUID) -> OwnerNode:
        node = self._session.get(OwnerNode, node_id)
        if node is None:
            raise NotFound("This node does not exist.")
        return node

    def address(self, node: OwnerNode) -> NodeAddress:
        key = self._context.container.secret_box.open(node.api_key_encrypted)
        return NodeAddress(node.base_url, key)

    def own(self) -> list[OwnerNode]:
        return list(
            self._session.scalars(
                select(OwnerNode)
                .where(OwnerNode.owner_id == self._context.caller.account_id)
                .where(OwnerNode.state != NodeState.DEACTIVATED)
                .order_by(OwnerNode.name)
            )
        )

    def get_own(self, node_id: uuid.UUID) -> OwnerNode:
        """Only nodes assigned to the caller can be used (FR-019)."""
        node = self._session.get(OwnerNode, node_id)
        if node is None or node.owner_id != self._context.caller.account_id:
            raise NotFound("Choose one of your own nodes.")
        if node.is_deactivated:
            raise Conflict("This node is deactivated.", code="node_deactivated")
        return node

    def handles(self, node: OwnerNode) -> list[DatasetFacts]:
        try:
            return self._context.container.nodes.datasets(self.address(node))
        except (NodeUnreachable, NodeRefused) as error:
            raise UpstreamUnavailable("Your node did not respond", code="node_down") from error

    def facts(self, node: OwnerNode, handle: str) -> DatasetFacts:
        """File facts read from the node, never from user input (FR-020)."""
        for facts in self.handles(node):
            if facts.handle == handle:
                return facts
        raise NotFound("Dataset handle not found", code="handle_not_found")
