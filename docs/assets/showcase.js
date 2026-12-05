/* Shared browser and GIF renderer for the recorded synthetic notification trace. */
(() => {
    "use strict";

    const color = {
        canvas: "#101923", panel: "#192838", border: "#395167", text: "#edf2fb",
        muted: "#becbd9", mint: "#85e1c4", amber: "#ffc879", blue: "#a9c5ff",
        track: "#2b4255", phone: "#131f2c",
    };
    const interval = 1550;

    function escape(value) {
        return String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;")
            .replaceAll(">", "&gt;").replaceAll('"', "&quot;");
    }

    function text(x, y, value, size, fill = color.text, weight = 550, anchor = "start") {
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

    function taskLabel(step) {
        return step.id === "working" ? "Running" : "Completed";
    }

    function transportLabel(step) {
        const status = step.last_http_status;
        if (status === null) return "No delivery request yet";
        return status >= 200 && status < 300 ? "HTTP " + status + " · accepted" : "HTTP " + status + " · unavailable";
    }

    function traceSummary(step) {
        return taskLabel(step) + ". " + step.queue_count + " pending, " + step.send_attempts + " attempts, "
            + step.accepted_count + " phone preview alerts. " + transportLabel(step) + ".";
    }

    function taskQueue(step, x, y) {
        const running = step.id === "working";
        const statusColor = running ? color.blue : color.mint;
        const queueColor = step.queue_count > 0 ? color.amber : color.mint;
        const transportColor = step.last_http_status >= 400 ? color.amber
            : step.last_http_status !== null ? color.mint : color.muted;
        const activity = {
            working: "Waiting for task completion",
            queued: "Idle check passed",
            retry: "Pending retry retained",
            delivered: "Queue cleared after acceptance",
            deduplicated: "Repeat completion skipped",
        }[step.id] ?? step.title;
        return `<g transform="translate(${x} ${y})">
            ${rect(0, 0, 478, 125, color.canvas, color.border, 13)}
            ${text(21, 33, "Codex task", 17, color.muted, 660)}
            ${text(21, 79, "Sample task", 29, color.text, 740)}
            ${rect(345, 39, 111, 32, color.track, statusColor, 8)}
            ${text(400, 60, taskLabel(step), 15, statusColor, 700, "middle")}

            ${rect(0, 141, 478, 222, color.canvas, color.border, 13)}
            ${text(21, 175, "Delivery queue", 17, color.muted, 660)}
            ${text(21, 228, step.queue_count, 40, queueColor, 740)}
            ${text(22, 251, "Pending", 15, color.muted)}
            ${text(183, 228, step.send_attempts, 40, color.text, 740)}
            ${text(184, 251, "Send attempts", 15, color.muted)}
            ${text(355, 228, step.accepted_count, 40, color.text, 740)}
            ${text(356, 251, "Accepted", 15, color.muted)}
            <path d="M21 268H456" stroke="${color.border}"/>
            ${text(21, 300, transportLabel(step), 17, transportColor, 690)}
            ${text(21, 332, activity, 16, color.muted)}
        </g>`;
    }

    function phonePreview(step, x, y) {
        const received = step.accepted_count > 0;
        const alert = received
            ? rect(20, 118, 212, 125, "#22394a", color.mint, 13)
                + text(37, 150, "Completion alert", 17, color.mint, 720)
                + text(37, 187, "Sample task completed", 17, color.text, 690)
                + text(37, 217, "Simulated phone alert", 14, color.muted)
            : `<g transform="translate(125 145)">
                <path d="M-12 5h24l-4-4v-7a8 8 0 0 0-16 0v7Zm9 5a4 4 0 0 0 6 0"
                      fill="none" stroke="${color.muted}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>
                ${text(0, 43, "Waiting for", 16, color.muted, 550, "middle")}
                ${text(0, 67, "a completion alert", 16, color.muted, 550, "middle")}
            </g>`;
        return `<g transform="translate(${x} ${y})">
            ${rect(0, 0, 252, 363, color.canvas, color.border, 27)}
            ${rect(10, 10, 232, 343, color.phone, "none", 20)}
            ${rect(112, 16, 29, 4, color.track, "none", 2)}
            ${text(22, 59, "Phone preview", 15, color.muted, 680)}
            ${text(230, 93, step.accepted_count + (step.accepted_count === 1 ? " alert" : " alerts"), 17,
               received ? color.mint : color.muted, 680, "end")}
            ${alert}
            ${rect(95, 331, 62, 3, color.track, "none", 2)}
        </g>`;
    }

    function replayScene(step, mobile = false) {
        const colorSignal = step.last_http_status >= 400 ? color.amber
            : step.accepted_count > 0 ? color.mint : color.border;
        const cross = mobile
            ? `<path d="M250 376v27" stroke="${colorSignal}" stroke-width="2" stroke-dasharray="4 5"/>`
            : `<path d="M508 214h82" stroke="${colorSignal}" stroke-width="2" stroke-dasharray="4 5"/>`;
        const body = taskQueue(step, 12, 12) + phonePreview(step, mobile ? 124 : 607, mobile ? 410 : 12) + cross;
        return svg("Simulated task, delivery queue and phone", traceSummary(step), mobile ? 502 : 872,
            mobile ? 786 : 384, body);
    }

    function wrapMessage(message, limit = 87) {
        const lines = [""];
        for (const word of message.split(" ")) {
            const index = lines.length - 1;
            const candidate = (lines[index] + " " + word).trimStart();
            if (candidate.length > limit && lines[index]) lines.push(word);
            else lines[index] = candidate;
        }
        return lines;
    }

    function gifFrame(replay, index, progress = 1) {
        const step = replay.steps[index];
        const description = wrapMessage(step.message).map((line, row) =>
            text(27, 154 + 22 * row, line, 16, color.muted)
        ).join("");
        const position = (index + progress) / replay.steps.length;
        const progressColor = step.id === "retry" ? color.amber : color.mint;
        const scene = `<svg x="14" y="185" width="872" height="384" viewBox="0 0 872 384">${replayScene(step)}</svg>`;
        const body = rect(0, 0, 900, 600, color.canvas)
            + text(27, 38, "Codex ntfy Notifier · Offline simulation", 17, color.mint, 740)
            + text(27, 83, "From task completion to phone alert", 36, color.text, 750)
            + text(27, 126, step.title, 22, color.text, 730)
            + text(873, 125, "Step " + (index + 1) + " / " + replay.steps.length + " · +" + step.elapsed_s + " s",
                16, color.muted, 620, "end")
            + description + scene + rect(27, 575, 846, 5, color.track, "none", 3)
            + rect(27, 575, 846 * position, 5, progressColor, "none", 3);
        return svg("Completion replay", step.title + ". " + traceSummary(step), 900, 600, body);
    }

    function validateReplay(replay) {
        if (replay.schema_version !== 1 || replay.simulation !== true || !Array.isArray(replay.steps)
            || replay.steps.length < 2) throw new Error("Unsupported replay data.");
        return replay;
    }

    function browserReplay(replay) {
        const find = (id) => document.getElementById(id);
        const title = find("step-title");
        const message = find("step-message");
        const scene = find("showcase-scene");
        const announcement = find("announcement");
        const [previous, play, next, slider, counter] = [
            "replay-prev", "replay-play", "replay-next", "replay-range", "replay-count",
        ].map(find);
        const narrow = window.matchMedia("(max-width: 580px)");
        const last = replay.steps.length - 1;
        let index = 0;
        let playing = false;
        let timer = null;

        function render() {
            const step = replay.steps[index];
            title.textContent = step.title;
            message.textContent = step.message;
            scene.innerHTML = replayScene(step, narrow.matches);
            counter.textContent = (index + 1) + " / " + (last + 1) + " · +" + step.elapsed_s + " s";
            slider.value = index;
            slider.setAttribute("aria-valuetext", "Step " + (index + 1) + " of " + (last + 1) + ". " + step.title);
            previous.disabled = index === 0;
            next.disabled = index === last;
            play.textContent = playing ? "Pause replay" : index === last ? "Replay from start" : "Play replay";
            announcement.textContent = step.title + ". " + traceSummary(step);
        }

        function stop() {
            window.clearTimeout(timer);
            timer = null;
            playing = false;
        }

        function schedule() {
            timer = window.setTimeout(() => {
                index += 1;
                if (index === last) stop();
                else schedule();
                render();
            }, interval);
        }

        function jump(target) {
            stop();
            index = target;
            render();
        }

        previous.addEventListener("click", () => jump(index - 1));
        next.addEventListener("click", () => jump(index + 1));
        slider.addEventListener("input", () => jump(Number(slider.value)));
        play.addEventListener("click", () => {
            if (playing) stop();
            else {
                if (index === last) index = 0;
                playing = true;
                schedule();
            }
            render();
        });
        narrow.addEventListener("change", render);
        document.addEventListener("visibilitychange", () => {
            if (document.hidden && playing) {
                stop();
                render();
            }
        });
        slider.max = last;
        find("replay-status").hidden = true;
        find("replay-content").hidden = false;
        render();
    }

    if (typeof document !== "undefined") {
        const replayUrl = new URL("../assets/showcase-replay.json", document.baseURI);
        fetch(replayUrl)
            .then((response) => {
                if (!response.ok) throw new Error("Replay data unavailable.");
                return response.json();
            })
            .then(validateReplay)
            .then(browserReplay)
            .catch(() => {
                document.getElementById("replay-status").textContent =
                    "The replay data could not be loaded. Open this page from GitHub Pages or a local static server.";
            });
    }
    if (typeof module !== "undefined") module.exports = { gifFrame, replayScene, validateReplay };
})();
