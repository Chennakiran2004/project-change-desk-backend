"""
Seed the assessment's demo data: Alpha and Beta, their projects and the test accounts.

    python manage.py seed_demo --password "choose-a-password"

The password is passed in at run time (or read from the SEED_PASSWORD environment
variable) so that no credential lives in the repository.
Both organisations go through the same onboarding function, which is the proof that
Beta was onboarded without copying any code.
"""

import os

from django.core.management.base import BaseCommand, CommandError

from core.management.commands.onboard_org import onboard_organisation

DEMO_ORGANISATIONS = [
    {
        "name": "Alpha",
        "project_name": "Cedar Heights",
        "brand_color": "#6b3f63",  # plum
        "require_reject_comment": True,
        "users": [
            ("alpha_designer", "designer"),
            ("alpha_reviewer", "reviewer"),
            ("alpha_marketing", "marketing"),
            # Not in the brief's list; added so Sales alerts can be shown in the demo.
            ("alpha_sales", "sales"),
        ],
    },
    {
        "name": "Beta",
        "project_name": "Maple Court",
        "brand_color": "#2e7d32",  # green
        "require_reject_comment": False,
        "users": [
            ("beta_reviewer", "reviewer"),
        ],
    },
]


class Command(BaseCommand):
    help = "Create the Alpha and Beta demo organisations and the seeded test accounts."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password", default=os.environ.get("SEED_PASSWORD", ""),
            help="Password for all seeded test accounts (default: $SEED_PASSWORD)",
        )

    def handle(self, *args, **options):
        if not options["password"]:
            raise CommandError("Give --password or set SEED_PASSWORD.")
        for config in DEMO_ORGANISATIONS:
            onboard_organisation(password=options["password"], **config)
            usernames = ", ".join(username for username, _ in config["users"])
            self.stdout.write(self.style.SUCCESS(
                f"{config['name']}: project '{config['project_name']}', users: {usernames}"
            ))
