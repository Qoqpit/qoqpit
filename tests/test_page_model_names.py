"""The names the page gives a session's model and effort, run as modules in a browser, and
the kernel taking a cloud's id of a model as that model, as the page names it."""

import json

from playwright.sync_api import Page

from qoqpit.kernel.session_records import same_model
from tests.page_modules import run
from tests.test_page_logic import page

__all__ = ["page"]
"""The fixture of the page's modules in a browser, which the tests take by its name."""


def test_a_model_is_named_as_a_person_says_it_however_its_id_is_dressed(page: Page) -> None:
    ids = [
        "claude-sonnet-5-5",
        "claude-opus-5-5[1m]",
        "eu.anthropic.claude-opus-5-5",
        "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        "claude-3-5-sonnet-latest",
        "claude-fable-5-2@20261101",
        "opus",
        "opusplan",
        "gpt-6.2-sol",
        "openai/gpt-6-astra",
        "o4-mini",
        "gemini-3.1-pro-preview",
        "claude-stand-in",
        "fake-large",
        "  ",
        None,
    ]
    result = run(
        page,
        f"""
        const {{ modelName }} = await import('/model-name.js');
        return {json.dumps(ids)}.map(modelName);
        """,
    )

    assert result == [
        "Sonnet 5.5",
        "Opus 5.5 1M",
        "Opus 5.5",
        "Haiku 4.5",
        "Sonnet 3.5",
        "Fable 5.2",
        "Opus",
        "Opus (plan mode)",
        "GPT-6.2 Sol",
        "GPT-6 Astra",
        "o4 mini",
        "gemini-3.1-pro-preview",
        "claude-stand-in",
        "fake-large",
        None,
        None,
    ]


def test_the_header_names_the_newest_reply_s_model_with_its_effort_and_the_raw_id(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const { modelLine, effortName } = await import('/model-name.js');
        const warning = 'claude-sonnet-5-5 was asked for, but the newest reply came from x';
        return {
            lines: [
                {},
                { model: 'claude-sonnet-5-5' },
                { model: 'claude-sonnet-5-5', answered: 'claude-sonnet-5-5', effort: 'high' },
                { model: null, answered: 'gpt-6.2-sol', effort: 'xhigh' },
                { model: 'claude-sonnet-5-5', answered: 'claude-opus-5-5', effort: null, warning },
                { answered: 'stand-in-model', effort: 'none' },
            ].map(modelLine),
            efforts: ['low', 'medium', 'high', 'xhigh', 'max', 'minimal', null].map(effortName),
        };
        """,
    )

    assert result["lines"] == [
        None,
        {"text": "Sonnet 5.5", "title": "claude-sonnet-5-5", "warning": False},
        {"text": "Sonnet 5.5 · High", "title": "claude-sonnet-5-5", "warning": False},
        {"text": "GPT-6.2 Sol · Extra high", "title": "gpt-6.2-sol", "warning": False},
        {
            "text": "Opus 5.5",
            "title": "claude-opus-5-5\nclaude-sonnet-5-5 was asked for, but the newest reply "
            "came from x",
            "warning": True,
        },
        {"text": "stand-in-model · None", "title": "stand-in-model", "warning": False},
    ]
    assert result["efforts"] == ["Low", "Medium", "High", "Extra high", "Max", "Minimal", ""]


def test_a_cloud_s_id_of_the_model_asked_for_is_that_model_to_the_kernel_and_the_page(
    page: Page,
) -> None:
    asked = "claude-sonnet-5-5"
    clouds = [
        "eu.anthropic.claude-sonnet-5-5",
        "us.anthropic.claude-sonnet-5-5-v1:0",
        "us-gov.anthropic.claude-sonnet-5-5-20261001-v2:1",
        "jp.anthropic.claude-sonnet-5-5",
        "au.anthropic.claude-sonnet-5-5-20261001",
        "global.anthropic.claude-sonnet-5-5-v1",
    ]
    names = run(
        page,
        f"""
        const {{ modelName }} = await import('/model-name.js');
        return {json.dumps([asked, *clouds])}.map(modelName);
        """,
    )

    assert [same_model(asked, cloud) for cloud in clouds] == [True] * len(clouds)
    assert not same_model(asked, "eu.anthropic.claude-sonnet-5")
    assert names == ["Sonnet 5.5"] * (len(clouds) + 1)
