/** @odoo-module **/

// Compare view: scroll-sync the two iframes and highlight differing blocks.

(function () {
    function init() {
        var draftFrame = document.getElementById("wpv_draft_frame");
        var pubFrame = document.getElementById("wpv_published_frame");
        var syncChk = document.getElementById("wpv_sync");
        var highChk = document.getElementById("wpv_highlight");
        var diffBox = document.getElementById("wpv_diff");
        var toggleBtn = document.getElementById("wpv_toggle_diff");

        if (!draftFrame || !pubFrame) {
            return;
        }

        document
            .querySelectorAll(".o_header, footer, .o_footer, #top_menu")
            .forEach(function (el) {
                el.style.display = "none";
            });

        if (toggleBtn) {
            toggleBtn.addEventListener("click", function () {
                diffBox.style.display =
                    diffBox.style.display === "none" ? "block" : "none";
            });
        }

        function normalize(html) {
            return html.replace(/\s+/g, " ").trim();
        }

        // A published_override_url may point to another origin; accessing the
        // frame document then throws. Degrade gracefully instead of breaking.
        function frameDoc(frame) {
            try {
                return frame.contentDocument;
            } catch {
                return null;
            }
        }

        function isCrossOrigin(frame) {
            return !frameDoc(frame);
        }

        function injectDiffStyle(doc) {
            var old = doc.getElementById("o_wpv_diff_style");
            if (old) {
                old.remove();
            }
            var st = doc.createElement("style");
            st.id = "o_wpv_diff_style";
            st.textContent =
                ".o_wpv_diff{outline:3px solid #dc3545 !important;outline-offset:2px;}";
            doc.head.appendChild(st);
        }

        function highlight() {
            var dDoc = frameDoc(draftFrame);
            var pDoc = frameDoc(pubFrame);
            if (!dDoc || !pDoc) {
                return;
            }
            [dDoc, pDoc].forEach(function (doc) {
                doc.querySelectorAll(".o_wpv_diff").forEach(function (el) {
                    el.classList.remove("o_wpv_diff");
                });
                injectDiffStyle(doc);
            });
            var dw = dDoc.querySelector("#wrap");
            var pw = pDoc.querySelector("#wrap");
            if (!dw || !pw) {
                return;
            }
            var db = Array.prototype.slice.call(dw.children);
            var pb = Array.prototype.slice.call(pw.children);
            var max = Math.max(db.length, pb.length);
            for (var i = 0; i < max; i++) {
                var a = db[i];
                var b = pb[i];
                var same = a && b && normalize(a.outerHTML) === normalize(b.outerHTML);
                if (!same) {
                    if (a) {
                        a.classList.add("o_wpv_diff");
                    }
                    if (b) {
                        b.classList.add("o_wpv_diff");
                    }
                }
            }
        }

        // Sync the two frames, ignoring the echo of our own scrollTo to avoid
        // feedback loops, and force instant scrolling (the theme is smooth).
        var syncHandlers = {draft: null, published: null};
        var programmatic = {draft: null, published: null};
        var pending = null;
        var rafId = null;

        function frameWin(name) {
            var frame = name === "draft" ? draftFrame : pubFrame;
            return frame && frame.contentWindow;
        }

        function otherName(name) {
            return name === "draft" ? "published" : "draft";
        }

        function injectFrameStyle(doc) {
            if (!doc || doc.getElementById("o_wpv_sync_style")) {
                return;
            }
            var st = doc.createElement("style");
            st.id = "o_wpv_sync_style";
            st.textContent =
                "html{scroll-behavior:auto !important;}html,body{overflow-anchor:none;}";
            doc.head.appendChild(st);
        }

        function flushSync() {
            rafId = null;
            var job = pending;
            pending = null;
            if (!job || !syncChk.checked) {
                return;
            }
            var target = otherName(job.source);
            var tw = frameWin(target);
            if (!tw) {
                return;
            }
            if (
                Math.abs(tw.scrollX - job.x) <= 1 &&
                Math.abs(tw.scrollY - job.y) <= 1
            ) {
                programmatic[target] = null;
                return;
            }
            // When the target is already at its own bottom and the source
            // scrolled beyond it (different page heights), do not yank the
            // source back on the echo.
            var targetDoc = null;
            try {
                targetDoc = tw.document;
            } catch {
                return;
            }
            var docEl = targetDoc.documentElement;
            var maxY = Math.max(0, docEl.scrollHeight - tw.innerHeight);
            if (job.y > maxY && tw.scrollY >= maxY - 1) {
                return;
            }
            tw.scrollTo(job.x, job.y);
            programmatic[target] = {x: tw.scrollX, y: tw.scrollY};
        }

        function makeSyncHandler(name) {
            return function () {
                if (!syncChk.checked) {
                    return;
                }
                var sw = frameWin(name);
                if (!sw) {
                    return;
                }
                var prog = programmatic[name];
                if (
                    prog &&
                    Math.abs(sw.scrollX - prog.x) <= 2 &&
                    Math.abs(sw.scrollY - prog.y) <= 2
                ) {
                    // Echo of our own scrollTo: consume the mark once.
                    programmatic[name] = null;
                    return;
                }
                programmatic[name] = null;
                pending = {source: name, x: sw.scrollX, y: sw.scrollY};
                if (rafId === null) {
                    rafId = requestAnimationFrame(flushSync);
                }
            };
        }

        function setupSync() {
            ["draft", "published"].forEach(function (name) {
                var w = frameWin(name);
                if (!w) {
                    return;
                }
                injectFrameStyle(w.document);
                if (syncHandlers[name]) {
                    w.document.removeEventListener("scroll", syncHandlers[name]);
                }
                var handler = makeSyncHandler(name);
                syncHandlers[name] = handler;
                w.document.addEventListener("scroll", handler);
            });
        }

        function clearHighlights() {
            [frameDoc(draftFrame), frameDoc(pubFrame)].forEach(function (doc) {
                if (doc) {
                    doc.querySelectorAll(".o_wpv_diff").forEach(function (el) {
                        el.classList.remove("o_wpv_diff");
                    });
                }
            });
        }

        function disableCrossOrigin() {
            // The published side may live on another origin, where the DOM is
            // not reachable. Turn the helper controls off with no error.
            if (isCrossOrigin(draftFrame) || isCrossOrigin(pubFrame)) {
                [syncChk, highChk].forEach(function (chk) {
                    chk.checked = false;
                    chk.disabled = true;
                });
                return true;
            }
            return false;
        }

        function onLoads() {
            if (disableCrossOrigin()) {
                return;
            }
            if (highChk.checked) {
                highlight();
            }
            if (syncChk.checked) {
                setupSync();
            }
        }

        draftFrame.addEventListener("load", onLoads);
        pubFrame.addEventListener("load", onLoads);
        highChk.addEventListener("change", function () {
            if (highChk.checked) {
                highlight();
            } else {
                clearHighlights();
            }
        });

        // The lazy bundle may load after the iframes already finished
        // loading; run the handlers directly in that case.
        if (frameDoc(draftFrame)?.readyState === "complete") {
            onLoads();
        }
        if (frameDoc(pubFrame)?.readyState === "complete") {
            onLoads();
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
