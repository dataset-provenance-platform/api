import uuid

from sqlalchemy import func, select

from app.core.context import Context
from app.core.errors import Conflict, NotFound, field_error
from app.core.hashing import canonical_hash
from app.core.states import TemplateState, move
from app.core.text import collapse
from app.modules.audit.actions import Action
from app.modules.licenses.models import DatasetLicense, LicenseTemplateVersion
from app.modules.licenses.schemas import LicenseTemplateCreation, LicenseTerms, LicenseView


def license_reference(
    code: str, version: int, attribution: str | None, conditions: str | None
) -> str:
    """The hash recorded on-chain for the license of a dataset version (FR-049)."""
    return canonical_hash(
        {
            "templateCode": code,
            "templateVersion": version,
            "attributionStatement": collapse(attribution or ""),
            "additionalConditions": collapse(conditions or ""),
        }
    )


def describe(license_: DatasetLicense) -> LicenseView:
    template = license_.template
    return LicenseView(
        template_version_id=template.id,
        code=template.code,
        version=template.version,
        name=template.name,
        summary=template.summary,
        full_text=template.full_text,
        conditions=[
            "Attribution is required."
            if template.attribution_required
            else "Attribution is not required.",
            "Results may be published."
            if template.publication_permitted
            else "Results must not be published.",
            "The trained model may be shared."
            if template.model_sharing_permitted
            else "The trained model must not be shared.",
        ],
        attribution_statement=license_.attribution_statement,
        additional_conditions=license_.additional_conditions,
        license_reference=license_.license_reference,
    )


class LicenseService:
    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    def all_versions(self) -> list[LicenseTemplateVersion]:
        return list(
            self._session.scalars(
                select(LicenseTemplateVersion).order_by(
                    LicenseTemplateVersion.code, LicenseTemplateVersion.version.desc()
                )
            )
        )

    def offered(self) -> list[LicenseTemplateVersion]:
        """Template versions an owner may choose now."""
        return [item for item in self.all_versions() if item.state is TemplateState.ACTIVE]

    def create(self, form: LicenseTemplateCreation) -> LicenseTemplateVersion:
        if self._latest_version(form.code):
            raise Conflict(
                "A license template with this code already exists.",
                code="template_code_taken",
                details=[{"field": "code", "message": "This code is already used."}],
            )
        return self._add(form.code, 1, form)

    def create_version(self, code: str, terms: LicenseTerms) -> LicenseTemplateVersion:
        """Editing a template adds a version; earlier versions never change (FR-046a)."""
        latest = self._latest_version(code)
        if not latest:
            raise NotFound("This license template does not exist.")
        return self._add(code, latest + 1, terms)

    def retire(self, template_version_id: uuid.UUID) -> LicenseTemplateVersion:
        template = self._session.get(LicenseTemplateVersion, template_version_id)
        if template is None:
            raise NotFound("This license template version does not exist.")
        if template.state is TemplateState.RETIRED:
            raise Conflict("This license version is already retired.", code="already_retired")
        move(template, TemplateState.RETIRED)
        self._context.services.audit.record(
            Action.TEMPLATE_RETIRE, target=f"{template.code} v{template.version}"
        )
        return template

    def attach(
        self,
        *,
        dataset_version_id: uuid.UUID,
        dataset_id: uuid.UUID,
        title: str,
        version_no: int,
        template_version_id: uuid.UUID,
        additional_conditions: str | None,
    ) -> DatasetLicense:
        """Build the license of a dataset version from exactly one offered template (FR-048)."""
        template = self._session.get(LicenseTemplateVersion, template_version_id)
        if template is None:
            raise field_error("licenseTemplateId", "Choose a license.")
        if template.state is TemplateState.RETIRED:
            raise field_error(
                "licenseTemplateId",
                "This license version is no longer offered",
                code="license_retired",
            )
        attribution = None
        if template.attribution_required:
            pseudonym = self._context.caller.pseudonym
            attribution = (
                f"“{collapse(title)}”, version {version_no}, dataset {dataset_id}, "
                f"provided by {pseudonym} through the Dataset Provenance and Licensing Platform."
            )
        return DatasetLicense(
            dataset_version_id=dataset_version_id,
            template_version_id=template.id,
            template=template,
            attribution_statement=attribution,
            additional_conditions=additional_conditions or None,
            license_reference=license_reference(
                template.code, template.version, attribution, additional_conditions
            ),
            created_at=self._context.now,
        )

    def _latest_version(self, code: str) -> int:
        query = select(func.max(LicenseTemplateVersion.version)).where(
            LicenseTemplateVersion.code == code
        )
        return self._session.scalar(query) or 0

    def _add(self, code: str, version: int, terms: LicenseTerms) -> LicenseTemplateVersion:
        template = LicenseTemplateVersion(
            id=uuid.uuid4(),
            code=code,
            version=version,
            name=terms.name,
            summary=terms.summary,
            full_text=terms.full_text,
            attribution_required=terms.attribution_required,
            publication_permitted=terms.publication_permitted,
            model_sharing_permitted=terms.model_sharing_permitted,
            state=TemplateState.ACTIVE,
            created_at=self._context.now,
        )
        self._session.add(template)
        self._session.flush()
        self._context.services.audit.record(Action.TEMPLATE_CREATE, target=f"{code} v{version}")
        return template
