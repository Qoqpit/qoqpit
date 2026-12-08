"""The page's choice of a new session's model source and model, and the model a row shows,
run as modules in a browser."""

from playwright.sync_api import Page

from tests.page_modules import run
from tests.test_page_logic import page

__all__ = ["page"]
"""The fixture of the page's modules in a browser, which the tests take by its name."""


def test_the_form_offers_each_source_s_models_and_gives_the_chosen_one(page: Page) -> None:
    result = run(
        page,
        """
        const own = { id: 'own', name: 'Own login', usable: true, reason: null,
            models: [{ id: 'small', name: 'Small' }] };
        const gateway = { id: 'gw', name: 'Gateway', usable: true, reason: null, models: [] };
        const broken = {
            id: 'broken', name: 'Broken', usable: false, reason: 'no key', models: [] };
        const where = { harness: 'h', place: 'p', folder: '/work', name: '' };
        const chosen = (list) => sidebar.modelChoices(list).chosen;
        return {
            choices: sidebar.modelChoices({ sources: [broken, gateway, own], default: 'own' }),
            fallback: [
                chosen({ sources: [broken, gateway], default: 'broken' }),
                chosen({ sources: [gateway], default: 'gone' }),
                chosen({ sources: [broken], default: 'broken' }),
            ],
            model: sidebar.newSession({ ...where, model: '{"source":"own","model":"small"}' }),
            source: sidebar.newSession({ ...where, model: '{"source":"gw"}' }),
            none: sidebar.newSession({ ...where, model: '' }),
        };
        """,
    )

    assert result["choices"] == {
        "groups": [
            {
                "label": "Broken (no key)",
                "disabled": True,
                "choices": [{"value": '{"source":"broken"}', "label": "Default model"}],
            },
            {
                "label": "Gateway",
                "disabled": False,
                "choices": [{"value": '{"source":"gw"}', "label": "Default model"}],
            },
            {
                "label": "Own login",
                "disabled": False,
                "choices": [
                    {"value": '{"source":"own"}', "label": "Default model"},
                    {"value": '{"source":"own","model":"small"}', "label": "Small"},
                ],
            },
        ],
        "chosen": '{"source":"own"}',
    }
    assert result["fallback"] == ['{"source":"gw"}', '{"source":"gw"}', None]
    where = {"harness": "h", "place": "p", "folder": "/work"}
    assert result["model"] == where | {"source": "own", "model": "small", "useDefaults": False}
    assert result["source"] == where | {"source": "gw", "useDefaults": False}
    assert result["none"] == where


def test_a_row_shows_the_model_that_answered_and_warns_of_another(page: Page) -> None:
    result = run(
        page,
        """
        const names = { harnesses: new Map(), places: new Map() };
        const base = { id: 's1', name: 'Fix it', harness: 'h', place: 'p', state: 'idle' };
        return [
            {},
            { model: 'small' },
            { model: 'small', answered: 'large',
                warning: 'small was asked for, but the newest reply came from large' },
            { state: 'interrupted', reason: 'it stopped', warning: 'w' },
            { namedBy: 'conversation', warning: 'w' },
            { namedBy: 'qoqpit' },
        ].map((fields) => {
            const shown = sidebar.describe({ ...base, ...fields }, names);
            return [shown.model, shown.warning, sidebar.rowTitle(shown)];
        });
        """,
    )

    assert result == [
        [None, None, "Idle"],
        ["small", None, "Idle"],
        [
            "large",
            "small was asked for, but the newest reply came from large",
            "Idle\nsmall was asked for, but the newest reply came from large",
        ],
        [None, "w", "Interrupted: it stopped\nw"],
        [None, "w", "Idle\nw\nNamed from the conversation"],
        [None, None, "Idle"],
    ]
