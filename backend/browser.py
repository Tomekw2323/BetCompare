"""
browser.py — wspólne helpery Playwright
Używane przez wszystkie scrapery.
"""

from playwright.async_api import async_playwright, Browser, BrowserContext, Page

from config import UA, ARGS, SKIP_DOMAINS
from utils import safe_json_loads


async def make_ctx(
    browser: Browser,
    extra_http_headers: dict | None = None,
    storage_state: dict | str | None = None,
) -> BrowserContext:
    """Tworzy kontekst przeglądarki z rozszerzoną anty-detekcją bota."""
    headers = {
        "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }
    if extra_http_headers:
        headers = {**headers, **extra_http_headers}
    ctx_kwargs = dict(
        user_agent=UA,
        locale="pl-PL",
        viewport={"width": 1366, "height": 900},
        extra_http_headers=headers,
        ignore_https_errors=True,
    )
    if storage_state is not None:
        ctx_kwargs["storage_state"] = storage_state
    ctx = await browser.new_context(**ctx_kwargs)
    # Rozbudowany skrypt anty-detekcji
    await ctx.add_init_script("""
        // Ukryj webdriver
        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});

        // Symuluj normalny Chrome
        window.chrome = {
            runtime: {
                onConnect: {addListener: () => {}},
                onMessage: {addListener: () => {}},
            },
            loadTimes: function(){},
            csi: function(){},
        };

        // Realistyczne pluginy
        Object.defineProperty(navigator, 'plugins', {
            get: () => {
                const arr = [
                    {name:'Chrome PDF Plugin', filename:'internal-pdf-viewer', description:'Portable Document Format'},
                    {name:'Chrome PDF Viewer', filename:'mhjfbmdgcfjbbpaeojofohoefgiehjai', description:''},
                    {name:'Native Client', filename:'internal-nacl-plugin', description:''},
                ];
                arr.__proto__ = PluginArray.prototype;
                return arr;
            }
        });

        // Normalne języki
        Object.defineProperty(navigator, 'languages', {get: () => ['pl-PL', 'pl', 'en-US', 'en']});

        // Ukryj automation w permissions
        const originalQuery = window.navigator.permissions?.query;
        if (originalQuery) {
            window.navigator.permissions.query = (parameters) =>
                parameters.name === 'notifications'
                    ? Promise.resolve({ state: Notification.permission })
                    : originalQuery(parameters);
        }

        // Ukryj że to headless
        Object.defineProperty(navigator, 'maxTouchPoints', {get: () => 0});
        Object.defineProperty(screen, 'colorDepth', {get: () => 24});
        Object.defineProperty(screen, 'pixelDepth', {get: () => 24});
    """)
    return ctx


async def click_cookies(page: Page) -> None:
    """Klika przycisk akceptacji cookies jeśli jest widoczny."""
    selectors = [
        "button:has-text('Zaakceptuj wszystkie')",
        "button:has-text('Zaakceptuj')",
        "button:has-text('Akceptuję')",
        "button:has-text('Akceptuj')",
        "button:has-text('Accept all')",
        "button:has-text('Agree')",
        "#onetrust-accept-btn-handler",
    ]
    for sel in selectors:
        try:
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=1200):
                await btn.click()
                await page.wait_for_timeout(400)
                return
        except Exception:
            pass


async def intercept_json(page: Page, url: str, wait_ms: int = 5000) -> list[dict]:
    """
    Wchodzi na URL i zbiera wszystkie odpowiedzi JSON.
    Używane przez Fuksiarz, eFortunę i Etoto do discovery.
    """
    collected = []

    async def on_resp(r):
        try:
            if r.status not in (200, 201):
                return
            if any(d in r.url.lower() for d in SKIP_DOMAINS):
                return
            ct = (r.headers.get("content-type", "") or "").lower()
            if "json" not in ct:
                return
            body = await r.body()
            if not body or len(body) < 50:
                return
            payload = safe_json_loads(body.decode("utf-8", "ignore"))
            if payload is not None:
                collected.append({"url": r.url, "data": payload})
        except Exception:
            pass

    page.on("response", on_resp)
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await click_cookies(page)
        await page.wait_for_timeout(wait_ms)
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(1500)
    except Exception as e:
        print(f"[intercept] {url[:90]}: {e}")
    try:
        page.remove_listener("response", on_resp)
    except Exception:
        pass

    return collected


async def launch_browser():
    """Helper — zwraca (playwright, browser). Caller musi zamknąć oba."""
    pw = await async_playwright().start()
    browser = await pw.chromium.launch(headless=True, args=ARGS)
    return pw, browser
