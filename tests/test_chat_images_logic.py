"""The logic of the chat's pictures, in a browser without a kernel: the pictures an answer
names and those it leaves as text, how a picture's size and details read, and thumbnails
that keep their box and are read only once they come near the view."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_an_answer_names_its_pictures_by_markdown_link_code_and_path(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            const { pictureNames, localPicture, markdown } = await import('/markdown.js');
            const holder = document.createElement('div');
            const live = '![Live](https://status.example.com/187.png)';
            holder.append(markdown(`${live} and ![Old](old.png)`));
            return {
                names: pictureNames([
                    'Drew ![Build time](charts/build%20time.png) beside `release/checks.png`,',
                    'see [the chart](file:///work/out/chart.webp) and /work/shots/a.jpg.',
                    'Not `notes.txt`, not https://example.com/x.png, not `two words.png`;',
                    'again `release/checks.png`, live at',
                    '![status.example.com/b/1.png](https://status.example.com/b/1.png).',
                    '```',
                    'inside/code/block.png',
                    '```',
                ].join('\\n')),
                local: ['data:image/png;base64,AA', 'C:/x.png', '~/x.png', 'a.PNG?raw=1']
                    .map(localPicture),
                links: [...holder.querySelectorAll('a')]
                    .map((a) => [a.textContent, a.getAttribute('href'), a.title]),
                text: holder.textContent,
                pictures: holder.querySelectorAll('img').length,
            };
        }"""
    )

    assert result["names"] == [
        {"path": "charts/build time.png", "label": "Build time"},
        {"path": "release/checks.png", "label": "release/checks.png"},
        {"path": "/work/out/chart.webp", "label": "/work/out/chart.webp"},
        {"path": "/work/shots/a.jpg", "label": "/work/shots/a.jpg"},
    ]
    assert result["local"] == [None, None, "~/x.png", "a.PNG"]
    assert result["links"] == [
        ["Live", "https://status.example.com/187.png", "Not loaded here; opens in the browser"]
    ]
    assert result["text"] == "Live and Old\n"
    assert result["pictures"] == 0


def test_sizes_counts_and_details_read_as_people_read_them(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            const images = await import('/chat-images.js');
            const MB = 1024 * 1024;
            return {
                sizes: [512, 18 * 1024, 4.2 * MB, 42 * MB].map(images.sizeText),
                lines: [1, 2].map(images.lookedLine),
                names: ['release-notes/checks.png', 'checks.png']
                    .map((p) => [images.fileName(p), images.folderName(p)]),
                details: images.pictureDetails(
                    { folder: 'release-notes', width: 1200, height: 616, size: 18 * 1024 }),
                large: images.shownPicture(
                    { mime: 'image/png', size: 42 * MB, large: true, data: null }),
                shown: images.shownPicture(
                    { mime: 'image/png', size: 3, large: false, data: 'AAAA' }),
                refused: images.refusalReason(
                    { message: 'Refused', reason: 'the file is not an image' }),
            };
        }"""
    )

    assert result == {
        "sizes": ["512 B", "18 KB", "4.2 MB", "42 MB"],
        "lines": ["Looked at 1 image", "Looked at 2 images"],
        "names": [["checks.png", "release-notes"], ["checks.png", ""]],
        "details": "release-notes · 1200 \N{MULTIPLICATION SIGN} 616 · 18 KB",
        "large": {"reason": "42 MB, too large to show here"},
        "shown": {"src": "data:image/png;base64,AAAA", "size": 3},
        "refused": "the file is not an image",
    }


def test_a_thumbnail_keeps_its_box_and_is_read_once_it_comes_near_the_view(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            for (const sheet of ['/tokens.css', '/chat-images.css']) {
                const style = document.createElement('style');
                style.textContent = await (await fetch(sheet)).text();
                document.head.append(style);
            }
            const { ChatPictures } = await import('/chat-images.js');
            const calls = [];
            const answers = [];
            const kernel = { call: (method, params) => new Promise((resolve, reject) => {
                calls.push([method, params]);
                answers.push({ resolve, reject });
            }) };
            const list = document.createElement('div');
            list.style.cssText = 'height: 300px; overflow: auto';
            document.body.append(list);
            const pictures = new ChatPictures({ kernel, session: () => ({ id: 's1' }) });
            const near = pictures.named([{ path: 'charts/a.png', label: 'charts/a.png' }]);
            const far = pictures.ofEvent(
                { id: 'e9', images: [{ mime: 'image/png', size: 70 }] });
            const gap = document.createElement('div');
            gap.style.height = '3000px';
            list.append(near, gap, far);
            const frame = () => new Promise(
                (done) => requestAnimationFrame(() => requestAnimationFrame(done)));
            const asked = async (count) => {
                while (calls.length < count) await frame();
            };
            await asked(1);
            await frame();
            const box = (node) => [node.offsetWidth, node.offsetHeight];
            const before = { calls: calls.length, box: box(near.querySelector('.msg-image')) };
            const alt = far.querySelector('img').alt;
            const data = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk'
                + '+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';
            answers[0].resolve({ mime: 'image/png', size: 70, large: false, data });
            await new Promise(
                (done) => near.querySelector('img').addEventListener('load', done, { once: true }));
            const after = box(near.querySelector('.msg-image'));
            list.scrollTop = list.scrollHeight;
            await asked(2);
            answers[1].reject({ message: 'Refused', reason: 'the picture is no longer kept' });
            await frame();
            return {
                before,
                after,
                label: near.querySelector('.msg-image').getAttribute('aria-label'),
                alt,
                calls,
                missing: list.querySelector('.msg-image-missing')?.textContent ?? null,
            };
        }"""
    )

    assert result["before"] == {"calls": 1, "box": [200, 130]}
    assert result["after"] == [200, 130]
    assert (result["label"], result["alt"]) == ("Open a.png", "Image 1")
    assert result["calls"] == [
        ["kernel.sessions.chat.image", {"id": "s1", "path": "charts/a.png"}],
        ["kernel.sessions.chat.image", {"id": "s1", "event": "e9", "index": 0}],
    ]
    assert result["missing"] == "Image 1· the picture is no longer kept"
