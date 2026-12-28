(function () {
    const activePageIntervals = new Set();
    const activePageTimeouts = new Set();
    const activePageListeners = [];
    const nativeSetInterval = window.setInterval.bind(window);
    const nativeClearInterval = window.clearInterval.bind(window);
    const nativeSetTimeout = window.setTimeout.bind(window);
    const nativeClearTimeout = window.clearTimeout.bind(window);
    const nativeDocumentAdd = document.addEventListener.bind(document);
    const nativeWindowAdd = window.addEventListener.bind(window);
    let runningPageScripts = true;
    let navigationRequest = null;
    let activeForm = null;
    let currentViewUrl = window.location.href;
    let lastPageFetchAt = Date.now();
    const PREFETCH_TTL_MS = 12000;
    const prefetchedPages = new Map();
    const inFlightPrefetches = new Map();
    let prefetchHoverTimer = null;
    let progressBarEl = null;
    let progressTimer = null;

    function ensureProgressBar() {
        if (progressBarEl && document.body.contains(progressBarEl)) return progressBarEl;
        const bar = document.createElement('div');
        bar.id = 'softNavProgress';
        bar.style.cssText = [
            'position:fixed',
            'top:0',
            'left:0',
            'height:3px',
            'width:0%',
            'z-index:99999',
            'pointer-events:none',
            'opacity:0',
            'background:linear-gradient(90deg,#667eea,#764ba2,#38bdf8)',
            'box-shadow:0 0 8px rgba(102,126,234,0.65)',
            'transition:width 180ms ease-out, opacity 200ms ease',
        ].join(';');
        document.body.appendChild(bar);
        progressBarEl = bar;
        return bar;
    }

    function startProgress() {
        const bar = ensureProgressBar();
        if (progressTimer) nativeClearInterval(progressTimer);
        bar.style.opacity = '1';
        bar.style.width = '18%';
        let pct = 18;
        progressTimer = nativeSetInterval(() => {
            pct = Math.min(88, pct + (90 - pct) * 0.18);
            bar.style.width = `${pct.toFixed(1)}%`;
        }, 120);
        const main = document.querySelector('.main-content');
        if (main) main.style.opacity = '0.75';
    }

    function finishProgress() {
        if (progressTimer) {
            nativeClearInterval(progressTimer);
            progressTimer = null;
        }
        const main = document.querySelector('.main-content');
        if (main) main.style.opacity = '';
        if (!progressBarEl) return;
        progressBarEl.style.width = '100%';
        nativeSetTimeout(() => {
            if (!progressBarEl) return;
            progressBarEl.style.opacity = '0';
            nativeSetTimeout(() => {
                if (progressBarEl && progressBarEl.style.opacity === '0') {
                    progressBarEl.style.width = '0%';
                }
            }, 220);
        }, 80);
    }

    function highlightNavLink(link) {
        if (!link) return;
        const sidebar = document.getElementById('sidebar');
        if (!sidebar || !sidebar.contains(link)) return;
        sidebar.querySelectorAll('.nav-link.active').forEach((el) => el.classList.remove('active'));
        if (link.classList.contains('nav-link')) link.classList.add('active');
    }

    function isPrefetchableLink(link) {
        if (!link || link.target || link.hasAttribute('download') || link.rel === 'external') return false;
        if (link.dataset.noSoftNavigation !== undefined) return false;
        const href = link.getAttribute('href');
        if (!href || href.startsWith('#')) return false;
        let url;
        try {
            url = new URL(href, currentViewUrl);
        } catch (_) {
            return false;
        }
        if (url.origin !== window.location.origin || !/^https?:$/.test(url.protocol)) return false;
        if (url.pathname.includes('/logout') || url.pathname.includes('/api/')) return false;
        if (url.href === currentViewUrl) return false;
        return url;
    }

    function getCachedPage(urlHref) {
        const cached = prefetchedPages.get(urlHref);
        if (!cached) return null;
        if (Date.now() - cached.ts > PREFETCH_TTL_MS) {
            prefetchedPages.delete(urlHref);
            return null;
        }
        return cached;
    }

    function prefetchUrl(urlHref) {
        if (getCachedPage(urlHref) || inFlightPrefetches.has(urlHref)) return;
        const promise = fetch(urlHref, {
            method: 'GET',
            credentials: 'same-origin',
            headers: {
                Accept: 'text/html',
                'X-Requested-With': 'XMLHttpRequest',
                'X-Zenalyze-Prefetch': '1',
            },
        })
            .then(async (response) => {
                if (!response.ok) return null;
                const html = await response.text();
                const entry = { html, url: response.url, ts: Date.now() };
                prefetchedPages.set(urlHref, entry);
                if (response.url && response.url !== urlHref) {
                    prefetchedPages.set(response.url, entry);
                }
                return entry;
            })
            .catch(() => null)
            .finally(() => {
                inFlightPrefetches.delete(urlHref);
            });
        inFlightPrefetches.set(urlHref, promise);
    }

    window.setInterval = function (callback, delay, ...args) {
        const timer = nativeSetInterval(callback, delay, ...args);
        if (runningPageScripts) activePageIntervals.add(timer);
        return timer;
    };
    window.clearInterval = function (timer) {
        activePageIntervals.delete(timer);
        nativeClearInterval(timer);
    };
    window.setTimeout = function (callback, delay, ...args) {
        if (!runningPageScripts) return nativeSetTimeout(callback, delay, ...args);
        let timer;
        timer = nativeSetTimeout(() => {
            activePageTimeouts.delete(timer);
            callback(...args);
        }, delay);
        activePageTimeouts.add(timer);
        return timer;
    };
    window.clearTimeout = function (timer) {
        activePageTimeouts.delete(timer);
        nativeClearTimeout(timer);
    };

    document.addEventListener = function (type, listener, options) {
        if (runningPageScripts) activePageListeners.push([document, type, listener, options]);
        nativeDocumentAdd(type, listener, options);
    };
    window.addEventListener = function (type, listener, options) {
        if (runningPageScripts) activePageListeners.push([window, type, listener, options]);
        nativeWindowAdd(type, listener, options);
    };

    function findMarker(root, markerText) {
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_COMMENT);
        let node;
        while ((node = walker.nextNode())) {
            if (node.data.trim() === markerText) return node;
        }
        return null;
    }

    function nodesBetween(start, end) {
        const nodes = [];
        for (let node = start && start.nextSibling; node && node !== end; node = node.nextSibling) {
            nodes.push(node);
        }
        return nodes;
    }

    function replaceMarkedNodes(currentDocument, nextDocument, startText, endText, insertNodes = true) {
        const currentStart = findMarker(currentDocument, startText);
        const currentEnd = findMarker(currentDocument, endText);
        const nextStart = findMarker(nextDocument, startText);
        const nextEnd = findMarker(nextDocument, endText);
        if (!currentStart || !currentEnd || !nextStart || !nextEnd) return [];

        nodesBetween(currentStart, currentEnd).forEach((node) => node.remove());
        const nextNodes = nodesBetween(nextStart, nextEnd);
        if (insertNodes) {
            nextNodes.forEach((node) => currentEnd.parentNode.insertBefore(node.cloneNode(true), currentEnd));
        }
        return nextNodes;
    }

    function stopCurrentPageWork() {
        activePageIntervals.forEach(nativeClearInterval);
        activePageIntervals.clear();
        activePageTimeouts.forEach(nativeClearTimeout);
        activePageTimeouts.clear();
        activePageListeners.forEach(([target, type, listener, options]) => {
            if (target === document) {
                document.removeEventListener(type, listener, options);
            } else {
                window.removeEventListener(type, listener, options);
            }
        });
        activePageListeners.length = 0;
        if (window.Chart && Chart.instances) {
            Object.values(Chart.instances).forEach((chart) => chart.destroy());
        }
    }

    function runPageScripts(scriptNodes) {
        runningPageScripts = true;
        try {
            scriptNodes
                .filter((node) => node.nodeName === 'SCRIPT' && !node.src && node.textContent.trim())
                .forEach((script) => {
                    const functionNames = [...script.textContent.matchAll(/\bfunction\s+([A-Za-z_$][\w$]*)\s*\(/g)]
                        .map((match) => match[1]);
                    const exportFunctions = [...new Set(functionNames)]
                        .map((name) => `try { window[${JSON.stringify(name)}] = eval(${JSON.stringify(name)}); } catch (_) {}`)
                        .join('\n');
                    const execute = new Function(
                        'window',
                        'document',
                        `${script.textContent}\n${exportFunctions}`,
                    );
                    execute.call(window, window, document);
                });
        } finally {
            runningPageScripts = false;
        }
        document.dispatchEvent(new Event('DOMContentLoaded', { bubbles: true }));
        document.dispatchEvent(new CustomEvent('zenalyze:page:loaded'));
    }

    function syncMessages(nextDocument) {
        const currentMessages = document.getElementById('pageMessages');
        const nextMessages = nextDocument.getElementById('pageMessages');
        if (currentMessages && nextMessages) currentMessages.innerHTML = nextMessages.innerHTML;
    }

    function showRequestError(message) {
        let notice = document.getElementById('softNavigationError');
        if (!notice) {
            notice = document.createElement('div');
            notice.id = 'softNavigationError';
            notice.className = 'alert alert-warning shadow-sm position-fixed top-0 start-50 translate-middle-x mt-3';
            notice.setAttribute('role', 'alert');
            notice.style.zIndex = '2000';
            document.body.appendChild(notice);
        }
        notice.textContent = message;
        nativeSetTimeout(() => notice.remove(), 6000);
    }

    function closeMobileSidebarOverlay() {
        if (typeof window.closeSidebar === 'function') {
            window.closeSidebar();
        } else {
            document.getElementById('sidebar')?.classList.remove('show');
            document.getElementById('sidebarOverlay')?.classList.remove('show');
            document.body.style.overflow = '';
        }
    }

    function applyPage(nextDocument, nextUrl, preservePosition) {
        const currentWrapper = document.querySelector('.dashboard-wrapper');
        const nextWrapper = nextDocument.querySelector('.dashboard-wrapper');
        const currentSidebar = currentWrapper && currentWrapper.querySelector('.sidebar');
        const nextSidebar = nextWrapper && nextWrapper.querySelector('.sidebar');
        const currentMain = currentWrapper && currentWrapper.querySelector('.main-content');
        const nextMain = nextWrapper && nextWrapper.querySelector('.main-content');
        if (!currentSidebar || !nextSidebar || !currentMain || !nextMain) return false;

        currentViewUrl = nextUrl;
        closeMobileSidebarOverlay();
        if (currentMain.innerHTML === nextMain.innerHTML && currentSidebar.innerHTML === nextSidebar.innerHTML) {
            return true;
        }

        const scrollPosition = window.scrollY;
        stopCurrentPageWork();
        replaceMarkedNodes(
            document,
            nextDocument,
            'dashboard-page-styles:start',
            'dashboard-page-styles:end',
        );
        const nextScripts = replaceMarkedNodes(
            document,
            nextDocument,
            'dashboard-page-scripts:start',
            'dashboard-page-scripts:end',
            false,
        );

        currentSidebar.replaceWith(nextSidebar.cloneNode(true));
        currentMain.replaceWith(nextMain.cloneNode(true));
        closeMobileSidebarOverlay();
        if (!preservePosition) {
            document.querySelectorAll('.modal-backdrop').forEach((backdrop) => backdrop.remove());
            document.body.classList.remove('modal-open');
            document.body.style.paddingRight = '';
        }
        document.title = nextDocument.title;
        document.documentElement.dataset.theme = nextDocument.documentElement.dataset.theme || 'light';
        syncMessages(nextDocument);
        document.body.style.overflow = '';
        runPageScripts(nextScripts);
        window.scrollTo(0, preservePosition ? scrollPosition : 0);
        return true;
    }

    async function fetchPage(url, options = {}) {
        if (navigationRequest) navigationRequest.abort();
        navigationRequest = new AbortController();
        const request = navigationRequest;
        const isGetNav = (!options.method || options.method === 'GET') && !options.form && !options.silent;
        let applyingPage = false;

        if (!options.silent) startProgress();

        try {
            let html = null;
            let finalUrl = url;
            let responseOk = true;

            if (isGetNav) {
                const cached = getCachedPage(url);
                if (cached) {
                    html = cached.html;
                    finalUrl = cached.url || url;
                } else if (inFlightPrefetches.has(url)) {
                    const prefetched = await inFlightPrefetches.get(url);
                    if (request.signal.aborted) return;
                    if (prefetched) {
                        html = prefetched.html;
                        finalUrl = prefetched.url || url;
                    }
                }
            }

            if (html === null) {
                const response = await fetch(url, {
                    ...options,
                    credentials: 'same-origin',
                    cache: 'no-store',
                    signal: request.signal,
                    headers: {
                        Accept: 'text/html',
                        'X-Requested-With': 'XMLHttpRequest',
                        ...(options.headers || {}),
                    },
                });
                responseOk = response.ok;
                finalUrl = response.url || url;
                html = await response.text();
                if (responseOk && isGetNav) {
                    const entry = { html, url: finalUrl, ts: Date.now() };
                    prefetchedPages.set(url, entry);
                    if (finalUrl !== url) prefetchedPages.set(finalUrl, entry);
                }
            }

            const nextDocument = new DOMParser().parseFromString(html, 'text/html');
            if (!responseOk) {
                showRequestError('The update could not be completed. Your current page has been kept.');
            } else {
                applyingPage = true;
                const applied = applyPage(nextDocument, finalUrl, options.preservePosition);
                applyingPage = false;
                if (!applied) {
                    if (options.form || options.silent) {
                        showRequestError('The update could not be completed. Your current page has been kept.');
                    } else {
                        window.location.assign(finalUrl);
                        return;
                    }
                } else {
                    lastPageFetchAt = Date.now();
                    if (isGetNav && !options.fromPopState && finalUrl && finalUrl !== window.location.href) {
                        try {
                            window.history.pushState({ softNav: true }, '', finalUrl);
                        } catch (_) {}
                    }
                }
            }
        } catch (error) {
            if (error.name !== 'AbortError') {
                console.error('Background page update failed.', error);
                if (applyingPage && !options.form && !options.silent) {
                    window.location.assign(url);
                } else if (!options.silent) {
                    showRequestError('Could not update this page. Check your connection and try again.');
                }
            }
        } finally {
            if (!options.silent) finishProgress();
            if (navigationRequest === request) navigationRequest = null;
            if (options.form && activeForm === options.form) {
                activeForm.removeAttribute('aria-busy');
                activeForm = null;
            }
        }
    }

    nativeDocumentAdd('pointerenter', (event) => {
        const target = event.target instanceof Element ? event.target : null;
        const link = target && target.closest('.sidebar a[href], .main-content a[href]');
        const url = isPrefetchableLink(link);
        if (!url) return;
        if (prefetchHoverTimer) nativeClearTimeout(prefetchHoverTimer);
        prefetchHoverTimer = nativeSetTimeout(() => prefetchUrl(url.href), 65);
    }, true);

    nativeDocumentAdd('pointerdown', (event) => {
        const target = event.target instanceof Element ? event.target : null;
        const link = target && target.closest('.sidebar a[href], .main-content a[href]');
        const url = isPrefetchableLink(link);
        if (url) prefetchUrl(url.href);
    }, true);

    nativeDocumentAdd('click', (event) => {
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        const clickTarget = event.target instanceof Element ? event.target : event.target.parentElement;
        const link = clickTarget && clickTarget.closest('a[href]');
        if (!link || link.target || link.hasAttribute('download') || link.rel === 'external' || link.dataset.noSoftNavigation !== undefined) return;

        const url = new URL(link.getAttribute('href'), currentViewUrl);
        const currentUrl = new URL(currentViewUrl);
        if (url.origin !== window.location.origin) return;
        if (url.pathname === currentUrl.pathname && url.search === currentUrl.search && url.hash) {
            event.preventDefault();
            let targetId;
            try {
                targetId = decodeURIComponent(url.hash.slice(1));
            } catch (_) {
                targetId = url.hash.slice(1);
            }
            const target = targetId ? document.getElementById(targetId) : null;
            if (target) target.scrollIntoView({ behavior: 'smooth' });
            else if (!targetId) window.scrollTo({ top: 0, behavior: 'smooth' });
            return;
        }
        if (!/^https?:$/.test(url.protocol)) return;

        event.preventDefault();
        highlightNavLink(link);
        closeMobileSidebarOverlay();
        fetchPage(url.href);
    });

    nativeDocumentAdd('submit', (event) => {
        const form = event.target;
        prefetchedPages.clear();
        if (!(form instanceof HTMLFormElement) || !form.hasAttribute('data-background-update')) return;
        if (event.defaultPrevented || activeForm) return;

        event.preventDefault();
        activeForm = form;
        form.setAttribute('aria-busy', 'true');
        const method = (form.method || 'GET').toUpperCase();
        const action = new URL(form.getAttribute('action') || currentViewUrl, currentViewUrl);
        const options = { method, form };
        if (method === 'GET') {
            new FormData(form).forEach((value, key) => {
                if (typeof value === 'string') action.searchParams.set(key, value);
            });
            options.method = 'GET';
        } else {
            options.body = new FormData(form);
        }
        fetchPage(action.href, options);
    });

    nativeWindowAdd('popstate', () => {
        if (window.location.href && window.location.href !== currentViewUrl) {
            fetchPage(window.location.href, { fromPopState: true });
        }
    });

    function canRefreshPage() {
        if (navigationRequest || activeForm) return false;
        if (document.querySelector('.zena-ai-frame')) return false;
        if (document.getElementById('sidebar')?.classList.contains('show')) return false;
        if (document.getElementById('sidebarOverlay')?.classList.contains('show')) return false;
        if (document.getElementById('activeChatBox') || document.querySelector('.radar-search-card')) return false;
        if (document.getElementById('chatStream') || document.getElementById('embeddedChatStream')) return false;
        if (document.getElementById('aiCompanionFrame')) return false;
        const floatingAiFrame = document.getElementById('floatingAiIframe');
        if (floatingAiFrame && floatingAiFrame.getAttribute('src') !== 'about:blank') return false;
        const activeElement = document.activeElement;
        if (activeElement && activeElement.closest('.main-content') &&
            activeElement.matches('input, textarea, select, [contenteditable="true"]')) return false;
        if (document.querySelector('.modal.show')) return false;
        const hasUnsavedInput = [...document.querySelectorAll('.main-content input, .main-content textarea, .main-content select')]
            .some((control) => {
                if (control.type === 'checkbox' || control.type === 'radio') {
                    return control.checked !== control.defaultChecked;
                }
                if (control.tagName === 'SELECT') {
                    return [...control.options].some((option) => option.selected !== option.defaultSelected);
                }
                return control.type !== 'hidden' && control.type !== 'submit' &&
                    control.type !== 'button' && control.type !== 'reset' &&
                    control.value !== control.defaultValue;
            });
        if (hasUnsavedInput) return false;
        return ![...document.querySelectorAll('.main-content video, .main-content audio')]
            .some((player) => !player.paused && !player.ended || player.currentTime > 0 && !player.ended);
    }

    function refreshCurrentPage() {
        if (document.visibilityState !== 'visible' || !canRefreshPage()) return;
        fetchPage(currentViewUrl, { preservePosition: true, silent: true });
    }

    nativeSetInterval(refreshCurrentPage, 120000);
    nativeDocumentAdd('visibilitychange', () => {
        if (document.visibilityState === 'visible' && (Date.now() - lastPageFetchAt) > 60000) {
            refreshCurrentPage();
        }
    });
    nativeSetTimeout(() => { runningPageScripts = false; }, 0);
})();
