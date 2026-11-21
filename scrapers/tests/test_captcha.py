"""The pluggable CAPTCHA handler (item 20): selection by setting, and the two handlers."""

import unittest
from unittest import mock

import django_setup

django_setup.setup()  # the default opener patches apps.listings.attention, an ORM module

from apps.listings.blocks import BlockKind  # noqa: E402

from realestate_spiders import captcha  # noqa: E402
from realestate_spiders.captcha import (  # noqa: E402
    Challenge,
    HumanHandler,
    NoopHandler,
    Outcome,
    get_handler,
    handler_from_settings,
)

CHALLENGE = Challenge(
    source="aruodas",
    url="https://www.aruodas.lt/namai/kretingoje/",
    kind=BlockKind.CAPTCHA,
    run_id=7,
)


class SelectionTest(unittest.TestCase):
    def test_default_is_the_human_handler(self) -> None:
        self.assertIsInstance(handler_from_settings({}), HumanHandler)

    def test_setting_picks_the_noop_handler(self) -> None:
        self.assertIsInstance(handler_from_settings({"CAPTCHA_HANDLER": "noop"}), NoopHandler)

    def test_setting_is_case_and_space_tolerant(self) -> None:
        self.assertIsInstance(handler_from_settings({"CAPTCHA_HANDLER": " Noop "}), NoopHandler)

    def test_unknown_name_names_the_registered_handlers(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            get_handler("capsolver")
        self.assertIn("human", str(ctx.exception))
        self.assertIn("noop", str(ctx.exception))

    def test_only_the_two_shipped_handlers_are_registered(self) -> None:
        self.assertEqual(captcha.registered(), ("human", "noop"))

    def test_register_adds_a_handler_and_refuses_duplicates(self) -> None:
        class Third:
            name = "third"

            def handle(self, challenge: Challenge) -> Outcome:
                return Outcome.GIVE_UP

        with mock.patch.dict(captcha._REGISTRY, clear=False):
            captcha.register("third", Third)
            self.assertIsInstance(get_handler("third"), Third)
            with self.assertRaises(ValueError):
                captcha.register("third", Third)
            with self.assertRaises(ValueError):
                captcha.register("Bad Name", Third)
        self.assertNotIn("third", captcha.registered())

    def test_handled_kinds_are_the_ones_a_person_can_clear(self) -> None:
        self.assertEqual(
            captcha.HANDLED_KINDS, {BlockKind.CAPTCHA, BlockKind.CHALLENGE, BlockKind.LOGIN}
        )


class HumanHandlerTest(unittest.TestCase):
    def test_opens_the_attention_item_and_waits(self) -> None:
        opener = mock.Mock()
        outcome = HumanHandler(opener=opener).handle(CHALLENGE)
        opener.assert_called_once_with(CHALLENGE)
        self.assertEqual(outcome, Outcome.WAITING_FOR_HUMAN)
        self.assertTrue(outcome.stops_crawl)

    def test_gives_up_when_nobody_could_be_asked(self) -> None:
        opener = mock.Mock(side_effect=RuntimeError("database down"))
        with self.assertLogs("realestate_spiders.captcha", "WARNING"):
            outcome = HumanHandler(opener=opener).handle(CHALLENGE)
        self.assertEqual(outcome, Outcome.GIVE_UP)
        self.assertTrue(outcome.stops_crawl)

    def test_default_opener_calls_the_attention_module(self) -> None:
        with mock.patch("apps.listings.attention.open_for_block") as open_for_block:
            HumanHandler().handle(CHALLENGE)
        open_for_block.assert_called_once_with(
            spider="aruodas",
            kind="captcha",
            url="https://www.aruodas.lt/namai/kretingoje/",
            run_id=7,
        )


class NoopHandlerTest(unittest.TestCase):
    def test_carries_on(self) -> None:
        outcome = NoopHandler().handle(CHALLENGE)
        self.assertEqual(outcome, Outcome.SOLVED)
        self.assertFalse(outcome.stops_crawl)


if __name__ == "__main__":
    unittest.main()
