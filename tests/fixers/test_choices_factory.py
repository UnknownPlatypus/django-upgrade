from __future__ import annotations

import sys

import pytest

from django_upgrade.data import Settings
from django_upgrade.main import get_choices_factory_module, load_pyproject
from tests.fixers.tools import check_noop, check_transformed

settings = Settings(
    target_version=(4, 2),
    choices_factory_module="hellowatt.models.choices",
)


def test_untransformed_no_configured_module():
    check_noop(
        """\
        from django.db import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        Settings(target_version=(4, 2)),
    )


def test_untransformed_in_migration_file():
    check_noop(
        """\
        from django.db import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        settings,
        filename="example/core/migrations/0001_initial.py",
    )


def test_untransformed_models_not_from_django_db():
    check_noop(
        """\
        from my_app import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_untransformed_other_choices_type():
    check_noop(
        """\
        from django.db import models

        class Suit(models.Choices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_untransformed_no_top_level_import():
    check_noop(
        """\
        def f():
            from django.db import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_untransformed_name_collision():
    check_noop(
        """\
        from django.db import models
        from other_place import TextChoices

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_transform_gis_models_module():
    check_transformed(
        """\
        from django.contrib.gis.db import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        """\
        from hellowatt.models.choices import TextChoices
        from django.contrib.gis.db import models

        class Suit(TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_transform_import_only_under_type_checking():
    check_transformed(
        """\
        from typing import TYPE_CHECKING

        from django.db import models

        if TYPE_CHECKING:
            from hellowatt.models.choices import TextChoices

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        """\
        from hellowatt.models.choices import TextChoices
        from typing import TYPE_CHECKING

        from django.db import models

        if TYPE_CHECKING:
            from hellowatt.models.choices import TextChoices

        class Suit(TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_transform_text_choices():
    check_transformed(
        """\
        from django.db import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        """\
        from hellowatt.models.choices import TextChoices
        from django.db import models

        class Suit(TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_transform_integer_choices():
    check_transformed(
        """\
        from django.db import models

        class Suit(models.IntegerChoices):
            HEARTS = 1
        """,
        """\
        from hellowatt.models.choices import IntegerChoices
        from django.db import models

        class Suit(IntegerChoices):
            HEARTS = 1
        """,
        settings,
    )


def test_transform_both_types_single_import():
    check_transformed(
        """\
        from django.db import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"

        class Rank(models.IntegerChoices):
            ACE = 1
        """,
        """\
        from hellowatt.models.choices import IntegerChoices, TextChoices
        from django.db import models

        class Suit(TextChoices):
            HEARTS = "hearts"

        class Rank(IntegerChoices):
            ACE = 1
        """,
        settings,
    )


def test_transform_import_already_present():
    check_transformed(
        """\
        from django.db import models
        from hellowatt.models.choices import TextChoices

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        """\
        from django.db import models
        from hellowatt.models.choices import TextChoices

        class Suit(TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_transform_import_aliased_not_reused():
    check_transformed(
        """\
        from django.db import models
        from hellowatt.models.choices import TextChoices as TC

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        """\
        from hellowatt.models.choices import TextChoices
        from django.db import models
        from hellowatt.models.choices import TextChoices as TC

        class Suit(TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_transform_after_docstring_and_future_import():
    check_transformed(
        """\
        '''App enums.'''
        from __future__ import annotations

        from django.db import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"
        """,
        """\
        '''App enums.'''
        from __future__ import annotations

        from hellowatt.models.choices import TextChoices
        from django.db import models

        class Suit(TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_transform_nested_class():
    check_transformed(
        """\
        from django.db import models

        class MyModel(models.Model):
            class Status(models.TextChoices):
                ACTIVE = "active"
        """,
        """\
        from hellowatt.models.choices import TextChoices
        from django.db import models

        class MyModel(models.Model):
            class Status(TextChoices):
                ACTIVE = "active"
        """,
        settings,
    )


def test_transform_other_bases_preserved():
    check_transformed(
        """\
        from django.db import models

        class Suit(SomeMixin, models.TextChoices):
            HEARTS = "hearts"
        """,
        """\
        from hellowatt.models.choices import TextChoices
        from django.db import models

        class Suit(SomeMixin, TextChoices):
            HEARTS = "hearts"
        """,
        settings,
    )


def test_transform_one_name_collides_other_inserted():
    check_transformed(
        """\
        from django.db import models
        from other_place import IntegerChoices

        class Suit(models.TextChoices):
            HEARTS = "hearts"

        class Rank(models.IntegerChoices):
            ACE = 1
        """,
        """\
        from hellowatt.models.choices import TextChoices
        from django.db import models
        from other_place import IntegerChoices

        class Suit(TextChoices):
            HEARTS = "hearts"

        class Rank(models.IntegerChoices):
            ACE = 1
        """,
        settings,
    )


def test_transform_full_models_file():
    check_transformed(
        """\
        from django.db import models

        class Suit(models.TextChoices):
            HEARTS = "hearts"

        class Card(models.Model):
            suit = models.CharField(choices=Suit.choices)
        """,
        """\
        from hellowatt.models.choices import TextChoices
        from django.db import models

        class Suit(TextChoices):
            HEARTS = "hearts"

        class Card(models.Model):
            suit = models.CharField(choices=Suit.choices_factory)
        """,
        Settings(
            target_version=(5, 2),
            choices_factory_module="hellowatt.models.choices",
        ),
        filename="models.py",
    )


@pytest.mark.skipif(sys.version_info < (3, 11), reason="Python 3.11+")
class TestGetChoicesFactoryModule:
    def test_no_pyproject(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        assert get_choices_factory_module(load_pyproject()) is None

    def test_empty_section(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(
            "[tool.django-upgrade]\n", encoding="utf-8"
        )
        assert get_choices_factory_module(load_pyproject()) is None

    def test_parses_config(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(
            "[tool.django-upgrade]\n"
            'choices-factory-module = "hellowatt.models.choices"\n',
            encoding="utf-8",
        )
        assert (
            get_choices_factory_module(load_pyproject()) == "hellowatt.models.choices"
        )

    def test_invalid_not_a_string(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(
            "[tool.django-upgrade]\nchoices-factory-module = 1\n",
            encoding="utf-8",
        )
        with pytest.raises(SystemExit, match="invalid choices-factory-module"):
            get_choices_factory_module(load_pyproject())

    def test_invalid_no_dot(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(
            '[tool.django-upgrade]\nchoices-factory-module = "hellowatt"\n',
            encoding="utf-8",
        )
        with pytest.raises(SystemExit, match="invalid choices-factory-module"):
            get_choices_factory_module(load_pyproject())
