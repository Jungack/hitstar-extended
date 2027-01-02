"""The admin page in a real browser (headless Chromium): from logging in to downloading
printed cards, in English and French, on a computer and on a phone.

Screenshots go to .proof/admin-*.png.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hitstar_extended import auth, server, tags
from tests.conftest import PROJECT, make_config
from tests.helpers import TEST_DATA, serving, writable_copy

playwright_api = pytest.importorskip("playwright.sync_api")
expect = playwright_api.expect
PROOF = PROJECT / ".proof"
PASSWORD = "correct horse battery"
DESKTOP = {"viewport": {"width": 1280, "height": 900}, "locale": "en-US"}
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True,
         "locale": "fr-FR"}
SINGLE = "Unknown Garage Band - Demo Take 3.mp3"
# Every message the page shows, so that a test waiting for one message can say which
# others came instead.
MESSAGES = """new MutationObserver((changes) => changes.forEach((change) => {
  for (const node of change.addedNodes) {
    if (node.classList?.contains("toast")) (window.messages ??= []).push(node.textContent);
  }
})).observe(document, { childList: true, subtree: true });"""


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("admin")
    library = writable_copy(TEST_DATA, tmp / "library")
    config = make_config(tmp, library, output_format="pdf")
    auth.write_password(config.admin_password_file, PASSWORD)
    with serving(server.create_site(config), **server.UVICORN_OPTIONS) as url:
        yield SimpleNamespace(url=url, config=config, library=library)


@pytest.fixture(scope="module")
def browser():
    with playwright_api.sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


def open_page(browser, site, problems, **options):
    context = browser.new_context(accept_downloads=True, **options)
    context.add_init_script(MESSAGES)
    page = context.new_page()
    page.on("pageerror", lambda error: problems.append(f"page error: {error}"))
    # Script errors and refusals (the page's Content-Security-Policy) show in the console;
    # answers like the 401 of a wrong password do too, and are checked on the page instead.
    page.on("console", lambda message: problems.append(f"console: {message.text}")
            if message.type == "error" and not message.text.startswith(
                "Failed to load resource") else None)
    page.goto(f"{site.url}/admin/")
    return context, page


def log_in(page, password=PASSWORD):
    page.get_by_label(re.compile("Password|Mot de passe")).fill(password)
    page.get_by_role("button", name=re.compile("Log in|Se connecter")).click()


def toast(page, text):
    try:
        expect(page.locator(".toast", has_text=text).first).to_be_visible(timeout=30000)
    except AssertionError as error:
        shown = page.evaluate("window.messages ?? []")
        raise AssertionError(f"no message {text!r}; the page showed {shown}") from error


def tab(page, name):
    tabs = page.locator("nav.tabs")
    tabs.get_by_role("link", name=name, exact=True).click()
    expect(tabs.locator("a[aria-current=page]")).to_have_text(name)


def open_folder(page, name):
    page.locator(".folder", has_text=name).get_by_role("button").first.click()


LEAKS = re.compile(r"\bnull\b|\bundefined\b|\[object |NaN")


def clean(page):
    """Nothing of the page's code shows as text (a value that was missing, say)."""
    expect(page.locator(".loading")).to_have_count(0)
    page.wait_for_load_state("networkidle")
    text = page.locator("body").inner_text()
    assert not LEAKS.search(text), LEAKS.search(text).group(0) + " in: " + text[:2000]


def images_loaded(page, selector):
    page.wait_for_function(
        f"() => [...document.querySelectorAll({selector!r})].length > 0 && "
        f"[...document.querySelectorAll({selector!r})].every(i => i.complete && "
        f"i.naturalWidth > 0)", timeout=30000)


def test_from_logging_in_to_downloaded_cards(site, browser):
    problems = []
    context, page = open_page(browser, site, problems, **DESKTOP)
    log_in(page, "wrong password")
    expect(page.get_by_text("wrong password")).to_be_visible()
    log_in(page)
    expect(page.get_by_text("No deck yet")).to_be_visible()
    clean(page)

    page.get_by_label("Name of the deck").fill("Family")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", name="Family")).to_be_visible()
    clean(page)
    page.get_by_role("link", name="Draft", exact=True).click()
    expect(page.get_by_text("The version has no cards yet: add songs.")).to_be_visible()
    clean(page)

    # Songs: a whole folder, then one file, whose missing year is fixed in its tags.
    tab(page, "Songs")
    page.get_by_role("button", name="Add from the library").click()
    open_folder(page, str(site.library))
    open_folder(page, "music")
    page.locator(".folder", has_text="Grauwerk").get_by_role("button",
                                                              name="Add all").click()
    page.locator("#modal").get_by_role("button", name="OK").click()
    toast(page, "3 songs added")
    expect(page.locator(".folder", has_text="Grauwerk")).to_contain_text("3 in this version")
    open_folder(page, "Singles")
    page.get_by_label(f"{SINGLE} in this version").check()
    expect(page.get_by_label(f"{SINGLE} in this version")).to_be_checked()
    expect(page.get_by_text("no year")).to_be_visible()
    clean(page)
    page.screenshot(path=PROOF / "admin-1-songs-library.png")
    page.get_by_role("button", name="Edit tags").click()
    page.locator("#modal input[name=year]").fill("1999")
    page.get_by_role("button", name="Write to the file").click()
    toast(page, "Tags written to the file.")
    expect(page.get_by_text("no year")).to_have_count(0)
    assert tags.read(site.library / "music/Singles" / SINGLE)["year"] == 1999

    # Photos: a year folder, and one more photo ticked, as thumbnails and as a list.
    tab(page, "Photos")
    page.get_by_role("button", name="Add from the library").click()
    open_folder(page, str(site.library))
    open_folder(page, "pictures")
    page.locator(".folder", has_text="2000").get_by_role("button", name="Add all").click()
    page.locator("#modal").get_by_role("button", name="OK").click()
    toast(page, "5 photos added")
    open_folder(page, "2012")
    page.get_by_label("beach.png in this version").check()
    expect(page.get_by_label("beach.png in this version")).to_be_checked()
    images_loaded(page, ".thumbs img")
    heights = page.eval_on_selector_all(".thumbs .pic", "pics => pics.map(p => p.offsetHeight)")
    assert len(set(heights)) == 1, heights  # a tall photo doesn't stretch its box
    clean(page)
    page.screenshot(path=PROOF / "admin-2-photos-thumbnails.png")
    page.get_by_role("button", name="List").click()
    expect(page.locator("table").get_by_text("IMG_0001.jpg")).to_be_visible()
    page.get_by_role("button", name="Thumbnails").click()
    page.get_by_role("button", name="In this version").click()
    expect(page.locator(".thumbs .thumb")).to_have_count(6)  # the version's photos
    clean(page)
    tab(page, "Songs")
    page.get_by_role("button", name="In this version").click()
    expect(page.get_by_role("cell", name="Regen über Köln", exact=True)).to_be_visible()
    clean(page)

    # Cards: choose a photo by hand, preview the card.
    tab(page, "Cards & photos")
    expect(page.locator(".tile")).to_have_count(4)
    images_loaded(page, ".tile img")
    first = page.locator(".tile").first
    first.get_by_role("button", name="Choose photo").click()
    page.locator("#modal select").select_option("all")
    page.locator("#modal").get_by_title("Use this photo").last.click()
    expect(page.locator(".tile").first.get_by_text("chosen by hand")).to_be_visible()
    clean(page)
    images_loaded(page, ".tile img")
    page.screenshot(path=PROOF / "admin-3-cards.png", full_page=True)
    # The same without messages and tasks, for the README (docs/images/admin-cards.jpg).
    covers = page.locator(".toasts, .jobs")
    covers.evaluate_all("boxes => boxes.forEach(box => { box.style.visibility = 'hidden'; })")
    page.screenshot(path=PROOF / "docs-admin-cards.png")
    covers.evaluate_all("boxes => boxes.forEach(box => { box.style.visibility = ''; })")
    page.locator(".tile").first.get_by_role("button", name="Preview").click()
    images_loaded(page, "#modal .previews img")
    page.screenshot(path=PROOF / "admin-4-preview.png")
    page.keyboard.press("Escape")

    # Settings, then commit with a name.
    tab(page, "Settings")
    page.get_by_label("Photos for songs").select_option("random")
    expect(page.get_by_label("When no photo is of the song's year")).to_be_disabled()
    page.get_by_role("button", name="Save").click()
    toast(page, "Settings saved.")
    clean(page)
    tab(page, "Overview")
    page.get_by_role("button", name="Commit").click()
    page.locator("#modal input").fill("Noël")
    page.locator("#modal").get_by_role("button", name="Commit").click()
    toast(page, "Committed as v1: 4 new cards play now.")
    expect(page.locator("h1")).to_have_text("v1 – Noël")
    clean(page)

    # Print a test sheet and download it.
    tab(page, "Prints")
    page.get_by_role("button", name="Test sheet").click()
    toast(page, "4 cards printed.")
    with page.expect_download() as download:
        page.get_by_role("link", name="Download all (zip)").click()
    assert download.value.suggested_filename == "Family - Noël - test-sheet.zip"
    with page.expect_download() as download:
        page.get_by_role("link", name=re.compile(r"^cards\.pdf")).click()
    assert Path(download.value.path()).read_bytes()[:4] == b"%PDF"
    clean(page)
    page.screenshot(path=PROOF / "admin-5-prints.png", full_page=True)

    # In French.
    page.get_by_role("button", name="FR", exact=True).click()
    expect(page.get_by_role("link", name="Impressions")).to_be_visible()
    expect(page.get_by_role("button", name="Feuille de test")).to_be_visible()
    tab(page, "Cartes et photos")
    expect(page.get_by_text("Cette version est validée")).to_be_visible()
    clean(page)
    page.get_by_role("link", name="Family").click()
    expect(page.get_by_role("heading", name="Historique")).to_be_visible()
    clean(page)
    page.get_by_role("button", name="EN", exact=True).click()
    page.get_by_role("button", name="Log out").click()
    expect(page.get_by_role("heading", name="Log in")).to_be_visible()
    context.close()
    assert problems == []


def test_the_page_on_a_phone_in_french(site, browser):
    """The deck the test above made, on a phone whose language is French."""
    problems = []
    context, page = open_page(browser, site, problems, **PHONE)
    log_in(page)
    expect(page.get_by_role("heading", name="Jeux")).to_be_visible()
    clean(page)
    page.screenshot(path=PROOF / "admin-6-phone-decks.png")
    page.get_by_role("link", name="Family").click()
    page.get_by_role("link", name=re.compile("v1")).first.click()
    tab(page, "Cartes et photos")
    expect(page.locator(".tile").first).to_be_visible()
    images_loaded(page, ".tile img")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    clean(page)
    page.screenshot(path=PROOF / "admin-7-phone-cards.png")
    tab(page, "Chansons")
    expect(page.get_by_role("cell", name="Regen über Köln", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    clean(page)
    page.screenshot(path=PROOF / "admin-8-phone-songs.png")
    context.close()
    assert problems == []


@pytest.mark.parametrize("answer", ["old", "none"])
def test_a_task_is_not_lost_to_a_late_or_missing_answer(site, browser, answer):
    """The page asks the server for its tasks after each page change, and while it waits
    for one. An answer to a question asked just before a task started doesn't list it
    ("old"), and a question can get no answer ("none"). Neither means the task is gone.
    Before 3.0.1 the page said it was, although the task ran and finished: on GitHub's
    test machine, that happened to the test sheet above."""
    problems = []
    context, page = open_page(browser, site, problems, **DESKTOP)
    log_in(page)
    page.get_by_label("Name of the deck").fill(f"Party {answer}")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", name=f"Party {answer}")).to_be_visible()
    page.get_by_role("link", name="Draft", exact=True).click()
    expect(page.get_by_text("The version has no cards yet: add songs.")).to_be_visible()
    clean(page)

    held = []  # the page's next question about tasks, which a page change asks
    page.route("**/admin/api/jobs", lambda route: held.append(route))
    tab(page, "Songs")
    while not held:
        page.wait_for_timeout(20)
    page.get_by_role("button", name="Add from the library").click()
    open_folder(page, str(site.library))
    open_folder(page, "music")
    page.locator(".folder", has_text="Grauwerk").get_by_role("button", name="Add all").click()
    with page.expect_response(lambda response: response.request.method == "POST"
                              and response.url.endswith("/add")) as started:
        page.locator("#modal").get_by_role("button", name="OK").click()
    assert started.value.status == 202  # a task, which the page now waits for
    page.wait_for_timeout(300)
    if answer == "old":
        held[0].fulfill(json={"jobs": []})  # as it was when asked: no such task yet
    else:
        held[0].abort()
    page.unroute("**/admin/api/jobs")  # the questions after it get the real answer
    toast(page, "3 songs added")
    context.close()
    assert problems == []
