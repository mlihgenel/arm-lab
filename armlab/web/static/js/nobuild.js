"use strict";
// Without the compiled panel only the old one opens. The one-time pairing ticket (#pair=...) and
// the page are in the fragment, which a plain link would drop.
for (const link of document.querySelectorAll("a")) link.hash = location.hash;
