/* Public pages: when the visitor is signed in, the "Try for free" buttons become "Dashboard"
   and point at the workspace instead of the sign-in flow. */
(function () {
  "use strict";
  fetch("/api/session", { credentials: "same-origin", headers: { Accept: "application/json" } })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (s) {
      if (!s || !s.signedIn) return;
      var links = document.querySelectorAll('a[href^="/login/external"]');
      Array.prototype.forEach.call(links, function (a) {
        var node = Array.prototype.find.call(a.childNodes, function (n) {
          return n.nodeType === 3 && n.nodeValue.trim() === "Try for free";
        });
        if (!node) return;
        node.nodeValue = "Dashboard";
        a.setAttribute("href", "/workspace.html");
      });
    })
    .catch(function () { /* stay on the signed-out buttons */ });
})();
