"""Prepares an installation: reference data and the first Administrator.

Running it again changes nothing that already exists.
"""

import argparse
import os

from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import get_settings
from app.core.context import Container, Context, build_container
from app.core.errors import Conflict
from app.core.states import TrainingMode
from app.modules.accounts.schemas import AdministratorCreation
from app.modules.admin.schemas import SubjectAreaCreation
from app.modules.jobs.models import TrainingTemplate
from app.modules.jobs.templates import BOUNDS, INSTALLED
from app.modules.licenses.defaults import DEFAULT_TEMPLATES
from app.modules.licenses.models import LicenseTemplateVersion

SUBJECT_AREAS = (
    ("news-media", "News and media"),
    ("education", "Education"),
    ("health", "Health"),
    ("agriculture", "Agriculture"),
    ("culture-history", "Culture and history"),
    ("law-government", "Law and government"),
    ("social-media", "Social media"),
    ("literature", "Literature"),
    ("other", "Other"),
)


def install_reference_data(context: Context) -> None:
    """License templates (FR-045), training templates and subject areas."""
    session, services = context.session, context.services
    existing = set(session.scalars(select(LicenseTemplateVersion.code)))
    for template in DEFAULT_TEMPLATES:
        if template.code not in existing:
            services.licenses.create(template)
    for installed in INSTALLED:
        if session.get(TrainingTemplate, installed["id"]) is None:
            modes = [mode.value for mode in TrainingMode]
            session.add(TrainingTemplate(**installed, modes=modes, bounds=BOUNDS, active=True))
    for code, name in SUBJECT_AREAS:
        if services.admin.subject_area(code) is None:
            services.admin.add_subject_area(SubjectAreaCreation(code=code, name=name))


def create_first_administrator(container: Container, name: str, email: str, password: str) -> None:
    form = AdministratorCreation(full_name=name, email=email, password=password)
    try:
        with container.context() as context:
            account = context.services.accounts.create_administrator(form)
            print(f"Administrator {account.pseudonym} was created.")
    except Conflict:
        print("The Administrator already exists.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin-name", default=os.environ.get("ADMIN_NAME"))
    parser.add_argument("--admin-email", default=os.environ.get("ADMIN_EMAIL"))
    options = parser.parse_args()
    container = build_container(get_settings())
    with container.context() as context:
        install_reference_data(context)
    # Only from the environment, so the password does not appear in the process list.
    password = os.environ.get("ADMIN_PASSWORD")
    if options.admin_name and options.admin_email and password:
        try:
            create_first_administrator(container, options.admin_name, options.admin_email, password)
        except ValidationError as error:
            problems = "; ".join(str(item["msg"]) for item in error.errors())
            raise SystemExit(f"The Administrator could not be created: {problems}") from None


if __name__ == "__main__":
    main()
