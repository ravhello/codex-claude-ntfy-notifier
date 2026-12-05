const assert = require("node:assert/strict");
const { test } = require("node:test");
const { illustratedScene, scenes } = require("../docs/assets/showcase.js");

for (const [source, task] of [
    ["codex", "Fix CSV export"],
    ["claude", "Review test gaps"],
]) {
    test(source + " publishes one completion before all three devices show the alert", () => {
        const [working, complete, delivered] = scenes;
        for (const step of [working, complete]) {
            const markup = illustratedScene(source, step);
            assert.equal((markup.match(/>Waiting<\/text>/g) ?? []).length, 3);
            assert.doesNotMatch(markup, />Completed<\/text>/);
        }

        const inFlight = illustratedScene(source, delivered, 0.45);
        assert.match(inFlight, />One completion<\/text>/);
        assert.doesNotMatch(inFlight, />Completed<\/text>/);

        const final = illustratedScene(source, delivered);
        assert.match(final, new RegExp('data-source="' + source + '"'));
        assert.deepEqual([...final.matchAll(/data-device="([^"]+)"/g)].map((match) => match[1]),
            ["phone", "tablet", "desktop"]);
        assert.equal((final.match(/>Completed<\/text>/g) ?? []).length, 3);
        assert.match(final, new RegExp(">" + task + "<"));
        assert.doesNotMatch(final, />Waiting<\/text>/);
    });
}
