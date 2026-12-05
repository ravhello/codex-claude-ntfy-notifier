/* Shared browser and GIF renderer for the illustrative notifier replay. */
(() => {
    "use strict";

    const theme = {
        canvas: "#101923", panel: "#17283a", border: "#39536a", text: "#eff5fb",
        muted: "#becbd9", mint: "#85e1c4", amber: "#ffc879", blue: "#a9c5ff",
        track: "#2b4255", phone: "#131f2c", glass: "#20374c",
    };
    const examples = {
        codex: { label: "ChatGPT Codex", host: "Windows / Linux", task: "Fix CSV export", phoneLines: ["Fix CSV", "export"], ink: theme.mint },
        claude: { label: "Claude Code", host: "Windows opt-in", task: "Review test gaps", phoneLines: ["Review test", "gaps"], ink: theme.amber },
    };
    const scenes = [
        { id: "working", title: "Task running", message: "The agent is still working on the host." },
        { id: "complete", title: "Task complete", message: "The notifier handles the completion on the host." },
        { id: "delivered", title: "One alert through the shared topic", message: "Subscribed device previews show the same task-specific alert." },
    ];
    const phaseDuration = [900, 700, 2450];
    const desktop = {
        size: [1000, 426], source: [30, 94], hub: [432, 175],
        devices: [
            { kind: "phone", name: "Phone", at: [656, 44], size: [95, 140] },
            { kind: "tablet", name: "Tablet", at: [801, 49], size: [165, 126] },
            { kind: "desktop", name: "Desktop / browser", at: [714, 238], size: [204, 129] },
        ],
        publish: [[360, 215], [432, 215]],
        fan: [
            [[582, 215], [625, 215], [625, 111], [656, 111]],
            [[582, 215], [625, 215], [625, 26], [884, 26], [884, 49]],
            [[582, 215], [625, 215], [625, 296], [714, 296]],
        ],
    };
    const narrow = {
        size: [540, 690], source: [105, 19], hub: [195, 297],
        devices: [
            { kind: "phone", name: "Phone", at: [18, 464], size: [95, 140] },
            { kind: "tablet", name: "Tablet", at: [134, 464], size: [164, 125] },
            { kind: "desktop", name: "Desktop / browser", at: [321, 464], size: [200, 125] },
        ],
        publish: [[270, 255], [270, 297]],
        fan: [
            [[270, 377], [270, 421], [66, 421], [66, 464]],
            [[270, 377], [270, 421], [216, 421], [216, 464]],
            [[270, 377], [270, 421], [421, 421], [421, 464]],
        ],
    };

    const clamp = (n) => Math.min(1, Math.max(0, n));
    const ease = (n) => 1 - (1 - clamp(n)) ** 3;
    const escape = (value) => String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;").replaceAll('"', "&quot;");

    function text(x, y, value, size, fill = theme.text, weight = 550, anchor = "start") {
        return `<text x="${x}" y="${y}" fill="${fill}" font-size="${size}" font-weight="${weight}"
            text-anchor="${anchor}">${escape(value)}</text>`;
    }

    function rect(x, y, width, height, fill, stroke = "none", radius = 0) {
        return `<rect x="${x}" y="${y}" width="${width}" height="${height}" rx="${radius}"
            fill="${fill}" stroke="${stroke}"/>`;
    }

    function svg(title, description, width, height, body) {
        return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"
            viewBox="0 0 ${width} ${height}" role="img" aria-label="${escape(title)}">
            <title>${escape(title)}</title><desc>${escape(description)}</desc>
            <g font-family="system-ui, Segoe UI, sans-serif">${body}</g>
        </svg>`;
    }

    function sourceCard(example, state, progress, [x, y], isClaude) {
        const working = state.id === "working";
        const status = working ? "Running" : "Task complete";
        const active = example.ink;
        const body = isClaude
            ? rect(21, 64, 288, 102, "#101922", theme.border, 8)
                + text(35, 91, "> " + example.task, 19, active, 730)
                + text(35, 125, working ? "Reviewing repository tests" : "Review finished", 15, theme.muted)
            : rect(21, 64, 288, 102, "#20364a", theme.border, 8)
                + text(37, 97, example.task, 23, theme.text, 740)
                + text(37, 129, working ? "Working on the change" : "Change finished", 15, theme.muted);
        const runningDots = working ? [0, 1, 2].map((n) => {
            const intensity = .39 + .61 * (1 + Math.cos(progress * 7 - n * 1.6)) / 2;
            return `<circle cx="${29 + n * 9}" cy="197" r="2.9" fill="${active}" opacity="${intensity}"/>`;
        }).join("") : `<path d="M25 197l5 6 13-15" fill="none" stroke="${active}" stroke-width="2.6"
           stroke-linecap="round" stroke-linejoin="round" opacity="${state.id === "complete" ? ease(progress) : 1}"/>`;
        return `<g data-source="${isClaude ? "claude" : "codex"}" transform="translate(${x} ${y})">
            ${rect(0, 0, 330, 236, theme.panel, theme.border, 17)}
            ${rect(21, 24, 5, 23, active, "none", 2)}
            ${text(36, 43, example.label, 22, theme.text, 750)}
            ${text(309, 43, example.host, 13, theme.muted, 570, "end")}
            ${body}
            ${runningDots}${text(57, 203, status, 17, active, 720)}
        </g>`;
    }

    function topicCard(step, active, [x, y]) {
        const warning = step.id === "retry";
        const border = warning ? theme.amber : active ? theme.mint : theme.border;
        const status = {
            queued: "Pending send", retry: "HTTP 503 · pending", deduplicated: "Repeat skipped",
        }[step.id] ?? (active ? "One completion" : "Awaiting completion");
        return `<g data-topic="shared" transform="translate(${x} ${y})">
            ${rect(0, 0, 150, 80, theme.panel, border, 13)}
            ${text(75, 25, "Shared ntfy topic", 16, theme.text, 730, "middle")}
            ${text(75, 53, status, 13, warning || active ? border : theme.muted, 620, "middle")}
        </g>`;
    }

    function deviceCard(device, example, presence) {
        const [x, y] = device.at;
        const [w, h] = device.size;
        const kind = device.kind;
        const inset = kind === "phone" ? 9 : 11;
        const vertical = kind === "desktop" ? 9 : 10;
        const viewW = w - inset * 2;
        const viewH = h - vertical * 2;
        const alertY = kind === "phone" ? 46 : 40;
        const labelOffset = kind === "desktop" ? 46 : 24;
        const compact = kind === "phone";
        const lines = compact ? example.phoneLines : [example.task];
        const alertCenter = alertY + (compact ? 30.5 : 28.5);
        const scale = .86 + .14 * presence;
        const body = presence > 0
            ? `<g opacity="${presence}"
                transform="translate(${w / 2} ${alertCenter}) scale(${scale}) translate(${-w / 2} ${-alertCenter})">
                ${rect(inset + 4, alertY, viewW - 8, compact ? 61 : 57, "#244356", theme.mint, 7)}
                ${text(inset + 11, alertY + 16, "Completed", 11.5, theme.mint, 730)}
                ${lines.map((line, index) => text(inset + 11, alertY + 34 + index * 14, line, compact ? 11 : 13, theme.text, 680)).join("")}
               </g>`
            : text(w / 2, h / 2 + 5, "Waiting", compact ? 13 : 15, theme.muted, 520, "middle");
        return `<g data-device="${kind}" transform="translate(${x} ${y})">
            ${rect(0, 0, w, h, theme.phone, presence > .8 ? theme.mint : theme.border, kind === "phone" ? 18 : 13)}
            ${rect(inset, vertical, viewW, viewH, theme.glass, "none", kind === "phone" ? 11 : 7)}
            ${kind === "phone" ? rect(w / 2 - 11, 16, 22, 3, theme.track, "none", 1.5) : ""}
            ${kind === "desktop" ? `<path d="M${w / 2} ${h}v15m-27 4h54" stroke="${theme.border}" stroke-width="3" stroke-linecap="round"/>` : ""}
            ${body}
            ${text(w / 2, h + labelOffset, device.name, 16, theme.text, 690, "middle")}
        </g>`;
    }

    function routePoint(points, fraction) {
        const segments = points.slice(1).map((end, i) =>
            Math.hypot(end[0] - points[i][0], end[1] - points[i][1])
        );
        let remaining = clamp(fraction) * segments.reduce((sum, length) => sum + length, 0);
        for (let n = 0; n < segments.length; n++) {
            const end = points[n + 1], start = points[n];
            if (remaining <= segments[n]) {
                const f = remaining / segments[n];
                return [start[0] + (end[0] - start[0]) * f, start[1] + (end[1] - start[1]) * f];
            }
            remaining -= segments[n];
        }
        return points.at(-1);
    }

    function routeLine(path, progress, active) {
        const positions = path.map((point) => point.join(",")).join(" ");
        const wire = `<polyline points="${positions}" fill="none" stroke="${active ? theme.mint : theme.border}"
                    stroke-width="2" stroke-linejoin="round" stroke-dasharray="4 7" opacity=".8"/>`;
        if (progress <= 0 || progress >= 1) return wire;
        const [x, y] = routePoint(path, progress);
        return wire + `<circle cx="${x}" cy="${y}" r="8" fill="${theme.mint}" opacity=".22"/>
                       <circle cx="${x}" cy="${y}" r="4.3" fill="${theme.mint}"/>`;
    }

    function illustratedScene(sourceId, step, progress = 1, mobile = false) {
        const example = examples[sourceId];
        const layout = mobile ? narrow : desktop;
        const publishing = step.id === "delivered" || step.id === "deduplicated";
        const phase = step.id === "deduplicated" ? 1 : progress;
        const onePulse = publishing ? clamp(phase / .22) : 0;
        const fanPulse = publishing ? clamp((phase - .22) / .37) : 0;
        const alerts = publishing ? ease((phase - .59) / .14) : 0;
        const body = routeLine(layout.publish, onePulse, onePulse >= 1)
            + layout.fan.map((path) => routeLine(path, fanPulse, fanPulse > 0)).join("")
            + sourceCard(example, step, progress, layout.source, sourceId === "claude")
            + topicCard(step, onePulse >= 1, layout.hub)
            + layout.devices.map((card) => deviceCard(card, example, alerts)).join("");
        const description = example.label + " illustrates " + example.task + ". " + step.title
            + ". Phone, tablet and desktop previews share the same ntfy topic.";
        return svg("Illustrative notification flow", description, ...layout.size, body);
    }

    function gifFrame(sourceId, index, motion) {
        const step = scenes[index];
        const progress = (index + motion) / scenes.length;
        const body = rect(0, 0, 1000, 565, theme.canvas)
            + text(30, 36, "Codex & Claude Code ntfy Notifier · Offline simulation", 18, theme.mint, 740)
            + text(30, 88, step.title, 33, theme.text, 740)
            + text(31, 120, step.message, 17, theme.muted, 540)
            + `<svg x="0" y="129" width="1000" height="426" viewBox="0 0 1000 426">${illustratedScene(sourceId, step, motion)}</svg>`
            + rect(30, 545, 940, 4, theme.track, "none", 2)
            + rect(30, 545, 940 * progress, 4, examples[sourceId].ink, "none", 2);
        return svg("Completion alert replay", examples[sourceId].label + ". " + step.title, 1000, 565, body);
    }

    function browserReplay() {
        const find = (id) => document.getElementById(id);
        const title = find("step-title"), message = find("step-message"), event = find("event-kind");
        const scene = find("showcase-scene"), announcement = find("announcement"), feedback = find("replay-status");
        const [previous, play, next, slider, counter] = ["replay-prev", "replay-play", "replay-next", "replay-range", "replay-count"].map(find);
        const modes = [...document.querySelectorAll("[data-source]")];
        const mobile = window.matchMedia("(max-width: 580px)");
        const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
        let source = "codex", trace = null, index = 0, progress = 1, playing = false, frame = null;
        let traceLoading = false;
        let requested = source;

        const steps = () => source === "trace" ? trace.steps : scenes;
        const shape = () => illustratedScene(source === "trace" ? "codex" : source, steps()[index], progress, mobile.matches);
        const last = () => steps().length - 1;

        function updateScene() {
            scene.innerHTML = shape();
        }

        function render() {
            const step = steps()[index];
            title.textContent = step.title;
            event.textContent = source === "trace" ? "Synthetic test trace" : "Illustrative replay";
            const stats = source === "trace"
                ? " " + step.queue_count + " pending · " + step.send_attempts + " attempts · " + step.accepted_count + " accepted."
                : "";
            message.textContent = step.message + stats;
            counter.textContent = (index + 1) + " / " + steps().length
                + (source === "trace" ? " · +" + step.elapsed_s + " s" : "");
            slider.max = last();
            slider.value = index;
            slider.setAttribute("aria-valuetext", "Step " + (index + 1) + " of " + steps().length + ". " + step.title);
            previous.disabled = index === 0;
            next.disabled = index === last();
            play.textContent = playing ? "Pause replay" : index === last() ? "Replay from start" : "Play replay";
            announcement.textContent = step.title + ". " + message.textContent;
            modes.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.source === source)));
            updateScene();
        }

        function stop() {
            window.cancelAnimationFrame(frame);
            frame = null;
            playing = false;
        }

        function run() {
            const duration = source === "trace" ? 1450 : phaseDuration[index];
            let started;
            function tick(now) {
                if (started === undefined) started = now - (reduced.matches || source === "trace" ? 0 : progress * duration);
                const elapsed = now - started;
                if (elapsed < duration) {
                    if (!reduced.matches && source !== "trace") {
                        progress = clamp(elapsed / duration);
                        updateScene();
                    }
                    frame = window.requestAnimationFrame(tick);
                } else {
                    progress = 1;
                    if (index === last()) {
                        stop();
                        render();
                    } else {
                        index += 1;
                        progress = reduced.matches || source === "trace" ? 1 : 0;
                        render();
                        run();
                    }
                }
            }
            frame = window.requestAnimationFrame(tick);
        }

        function jump(target) {
            stop();
            index = target;
            progress = 1;
            render();
        }

        function select(id) {
            stop();
            source = id;
            index = 0;
            progress = 1;
            feedback.hidden = true;
            render();
        }

        function choose(id) {
            requested = id;
            if (id !== "trace" || trace) {
                select(id);
                return;
            }
            if (traceLoading) return;
            stop();
            render();
            traceLoading = true;
            feedback.hidden = false;
            feedback.textContent = "Loading the synthetic trace…";
            fetch(new URL("../assets/showcase-replay.json", document.baseURI)).then((response) => {
                if (!response.ok) throw new Error("Trace data unavailable.");
                return response.json();
            }).then((data) => {
                if (data.schema_version !== 1 || data.simulation !== true || !Array.isArray(data.steps) || !data.steps.length) {
                    throw new Error("Unsupported trace data.");
                }
                trace = data;
                if (requested === "trace") select("trace");
            }).catch(() => {
                if (requested === "trace") {
                    feedback.textContent = "Open this page from GitHub Pages or a local static server to load the trace.";
                }
            }).finally(() => { traceLoading = false; });
        }

        previous.addEventListener("click", () => jump(index - 1));
        next.addEventListener("click", () => jump(index + 1));
        slider.addEventListener("input", () => jump(Number(slider.value)));
        modes.forEach((button) => button.addEventListener("click", () => choose(button.dataset.source)));
        play.addEventListener("click", () => {
            if (playing) stop();
            else {
                if (index === last()) index = 0;
                if (progress === 1 && !reduced.matches && source !== "trace") progress = 0;
                playing = true;
                run();
            }
            render();
        });
        mobile.addEventListener("change", updateScene);
        reduced.addEventListener("change", () => { if (reduced.matches) { progress = 1; updateScene(); } });
        document.addEventListener("visibilitychange", () => {
            if (document.hidden && playing) { stop(); render(); }
        });
        find("replay-content").hidden = false;
        render();
    }

    if (typeof document !== "undefined") browserReplay();
    if (typeof module !== "undefined") module.exports = { gifFrame, illustratedScene, phaseDuration, scenes };
})();
