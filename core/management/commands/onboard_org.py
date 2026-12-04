"""
Onboard one client organisation: its settings, a project and its users.

This is the whole onboarding process. No code is copied or changed per client.

Example:
    python manage.py onboard_org --name Gamma --project "Oak Park" \
        --brand-color "#7a3e9d" \
        --user gamma_designer:designer --user gamma_reviewer:reviewer \
        --password "choose-a-password"
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from core.models import Organisation, Project, User


def onboard_organisation(name, project_name, users, password, brand_color="#6b3f63", require_reject_comment=True):
    """Create or update an organisation with one project and its users. Safe to run twice."""
    valid_roles = {choice for choice, _ in User.Role.choices}
    for username, role in users:
        if role not in valid_roles:
            raise ValueError(f"Unknown role '{role}' for user '{username}'. Use one of: {sorted(valid_roles)}")

    with transaction.atomic():
        organisation, _ = Organisation.objects.update_or_create(
            slug=slugify(name),
            defaults={
                "name": name,
                "brand_color": brand_color,
                "require_reject_comment": require_reject_comment,
            },
        )
        Project.objects.get_or_create(organisation=organisation, name=project_name)

        for username, role in users:
            user, _ = User.objects.get_or_create(username=username)
            user.organisation = organisation
            user.role = role
            user.set_password(password)
            user.save()

    return organisation


class Command(BaseCommand):
    help = "Onboard a client organisation with a project and users."

    def add_arguments(self, parser):
        parser.add_argument("--name", required=True, help="Organisation name, e.g. Gamma")
        parser.add_argument("--project", required=True, help="First project name")
        parser.add_argument("--brand-color", default="#6b3f63", help="Hex colour for the header")
        parser.add_argument(
            "--user", action="append", default=[], metavar="USERNAME:ROLE",
            help="Repeat for each user. Roles: designer, reviewer, marketing, sales",
        )
        parser.add_argument("--password", required=True, help="Password for the created users")
        parser.add_argument(
            "--no-reject-comment", action="store_true",
            help="Allow reviewers to reject without a comment",
        )

    def handle(self, *args, **options):
        users = []
        for item in options["user"]:
            if ":" not in item:
                raise CommandError(f"--user must look like username:role, got '{item}'")
            username, role = item.split(":", 1)
            users.append((username.strip(), role.strip()))

        try:
            organisation = onboard_organisation(
                name=options["name"],
                project_name=options["project"],
                users=users,
                password=options["password"],
                brand_color=options["brand_color"],
                require_reject_comment=not options["no_reject_comment"],
            )
        except ValueError as error:
            raise CommandError(str(error))

        self.stdout.write(self.style.SUCCESS(
            f"Onboarded {organisation.name}: project '{options['project']}', {len(users)} user(s)."
        ))
