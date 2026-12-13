// Opens pages of the app in WebKit (the engine the Mac app's window uses), off screen, and reports script errors and pages
// that failed to load. Used by tests/run_tests.py (compiled on demand). Input: a JSON file of steps
// [{"name", "hash" ("" stays, "!x" reloads), "js"?: run after the page settles, "wait"?: seconds}]; output: one JSON line per step.
// Usage: pagecheck <base url> <steps.json>
import AppKit
import WebKit

let HOOK = """
window.__fgErr = [];
const keep = m => { try { window.webkit.messageHandlers.fg.postMessage(String(m).slice(0, 400)); } catch (e) {} };
addEventListener('error', e => { if (e.message && !/ResizeObserver loop/.test(e.message)) keep(e.message + ' (' + (e.filename || '').split('/').pop() + ':' + e.lineno + ')'); });
addEventListener('unhandledrejection', e => keep('unhandled promise: ' + (e.reason && (e.reason.stack || e.reason.message) || e.reason)));
window.__fgPending = 0;   // requests in flight: a page isn't ready while it still waits for its data
const of = window.fetch; window.fetch = (...a) => { window.__fgPending++; return of(...a).finally(() => { window.__fgPending--; }); };
const ce = console.error; console.error = (...a) => { keep('console.error: ' + a.map(String).join(' ')); ce.apply(console, a); };
"""
// a page that settled: its view has content and no "Could not load this page"
let PROBE = """
(() => { const v = document.querySelector('#view'); const t = v ? v.innerText : '';
  return JSON.stringify({ len: t.length, failed: /Could not load this page/.test(t) ? t.slice(0, 200) : '',
    viewer: !!(document.querySelector('#viewer') && !document.querySelector('#viewer').hidden) }); })()
"""

struct Step: Decodable { let name: String; let hash: String; let js: String?; let wait: Double?; let measure: Bool? }
// "measure": report "ms", the time from starting the step until the page shows content and its visible pictures have loaded
let READY = """
(() => { const v = document.querySelector('#view'); if (window.__fgPending > 0 || !v || v === window.__oldView || !v.innerText.trim() || /Loading…|Unlocking…/.test(v.innerText.slice(0, 200))) return false;
  const seen = el => {   // on screen, and not cut off by a scrolling row it sits in
    let r = el.getBoundingClientRect(); if (!r.width) return false;
    let box = { l: 0, t: 0, r: innerWidth, b: innerHeight };
    for (let p = el.parentElement; p; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.overflowX !== 'visible' || cs.overflowY !== 'visible') { const q = p.getBoundingClientRect(); box = { l: Math.max(box.l, q.left), t: Math.max(box.t, q.top), r: Math.min(box.r, q.right), b: Math.min(box.b, q.bottom) }; }
    }
    return r.right > box.l && r.left < box.r && r.bottom > box.t && r.top < box.b; };
  const im = [...v.querySelectorAll('img')].filter(seen);
  return im.every(i => i.complete); })()
"""

final class Checker: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    let base: String, steps: [Step]
    var i = 0, errors: [String] = [], loaded = false, t0 = Date(), ms: Double? = nil
    let web: WKWebView, win: NSWindow

    init(base: String, steps: [Step]) {
        self.base = base; self.steps = steps
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()   // nothing cached between runs
        // on screen (WebKit doesn't load lazy pictures in a window placed off screen), but almost invisible, behind other
        // windows and letting every click through, so it never gets in the way
        win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 900), styleMask: [.borderless], backing: .buffered, defer: false)
        win.ignoresMouseEvents = true
        web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1280, height: 900), configuration: cfg)
        super.init()
        cfg.userContentController.add(self, name: "fg")
        cfg.userContentController.addUserScript(WKUserScript(source: HOOK, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web.navigationDelegate = self
        win.contentView = web
        win.alphaValue = 0.01
        win.orderBack(nil)   // shown (a window that is never shown gets its timers throttled), behind the others
    }

    func userContentController(_ u: WKUserContentController, didReceive m: WKScriptMessage) { errors.append("\(m.body)") }

    func start() { next() }

    func next() {
        guard i < steps.count else { exit(0) }
        let s = steps[i]
        errors = []; t0 = Date(); ms = nil
        if i == 0 || s.hash.hasPrefix("!") {   // first step (or "!route"): a fresh page load
            loaded = false
            web.load(URLRequest(url: URL(string: base + "/#/" + s.hash.trimmingCharacters(in: CharacterSet(charactersIn: "!")))!))
            waitLoaded(tries: 0)
        } else if s.hash.isEmpty {   // stay on this page (a step that only runs its script)
            settle()
        } else {
            web.evaluateJavaScript("window.__oldView = document.querySelector('#view'); location.hash = '#/\(s.hash)'; 1") { _, _ in self.settle() }
        }
    }

    func waitLoaded(tries: Int) {
        if loaded || tries > 100 { settle(); return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { self.waitLoaded(tries: tries + 1) }
    }

    func webView(_ w: WKWebView, didFinish n: WKNavigation!) { loaded = true }
    func webView(_ w: WKWebView, didFail n: WKNavigation!, withError e: Error) { errors.append("load failed: \(e.localizedDescription)"); loaded = true }
    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) { errors.append("load failed: \(e.localizedDescription)"); loaded = true }

    func settle() {
        let s = steps[i]
        if s.measure == true && ms == nil { poll(tries: 0); return }
        DispatchQueue.main.asyncAfter(deadline: .now() + (s.wait ?? 2.0)) {
            if let js = s.js {
                self.web.evaluateJavaScript("(() => { \(js) })(); 1") { _, err in
                    if let err = err { self.errors.append("step script: \(err.localizedDescription)") }
                    DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) { self.report() }
                }
            } else { self.report() }
        }
    }

    func poll(tries: Int) {   // every 25 ms until READY (at most 15 s), then the usual settle
        web.evaluateJavaScript(READY) { r, _ in
            if (r as? Bool) == true || tries > 600 {
                self.ms = (r as? Bool) == true ? Date().timeIntervalSince(self.t0) * 1000 : -1
                self.settle()
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.025) { self.poll(tries: tries + 1) }
            }
        }
    }

    func report() {
        web.evaluateJavaScript(PROBE) { r, _ in
            var out: [String: Any] = ["name": self.steps[self.i].name, "errors": self.errors]
            if let ms = self.ms { out["ms"] = Int(ms) }
            if let t = r as? String, let d = t.data(using: .utf8), let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] { out.merge(o) { a, _ in a } }
            if let d = try? JSONSerialization.data(withJSONObject: out), let line = String(data: d, encoding: .utf8) { print(line); fflush(stdout) }
            self.i += 1
            self.next()
        }
    }
}

let args = CommandLine.arguments
guard args.count == 3, let data = FileManager.default.contents(atPath: args[2]), let steps = try? JSONDecoder().decode([Step].self, from: data) else {
    FileHandle.standardError.write("usage: pagecheck <base url> <steps.json>\n".data(using: .utf8)!); exit(2)
}
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)   // no Dock icon, never takes focus
let checker = Checker(base: args[1], steps: steps)
DispatchQueue.main.async { checker.start() }
DispatchQueue.main.asyncAfter(deadline: .now() + Double(steps.count) * 20 + 30) { FileHandle.standardError.write("pagecheck: timed out\n".data(using: .utf8)!); exit(3) }
app.run()
