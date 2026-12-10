
"use strict";

/* ==================================================
   SMART CAMPUS IoT
   Incheon National University
   202401648 김민아
   ================================================== */

const API_BASE = "/api/v1";

const state = {
    token: null,
    role: null,
    devices: new Map(),
    readings: new Map(),
    alerts: new Map(),
    commandHistory: [],
    eventSource: null,
    refreshTimer: null,
    sessionId: 0,
    controller: null
};

const $ = (id) => document.getElementById(id);

const SENSOR_NAMES = {
    env: "온습도 센서",
    co2: "CO₂ 센서",
    occupancy: "인원 센서",
    power: "전력 센서",
    door: "출입문 센서",
    imu: "IMU 센서",
    vent: "환기 장치"
};

const STATUS_NAMES = {
    online: "Online",
    stale: "Stale",
    offline: "Offline"
};

/* 1. 공통 유틸리티 */

function setText(id, value) {
    const element = $(id);

    if (element) {
        element.textContent = String(value ?? "-");
    }
}

function formatTime(timestamp) {
    if (timestamp == null) {
        return "-";
    }

    const date = new Date(timestamp);

    if (Number.isNaN(date.getTime())) {
        return "-";
    }

    return date.toLocaleString("ko-KR", {
        hour12: false
    });
}

function updateClock() {
    setText("current-time", formatTime(Date.now()));
}

function createElement(tag, className, text) {
    const element = document.createElement(tag);

    if (className) {
        element.className = className;
    }

    if (text != null) {
        element.textContent = String(text);
    }

    return element;
}

function createStatusBadge(status) {
    const safeStatus = Object.hasOwn(
        STATUS_NAMES, status
    ) ? status : "unknown";

    return createElement(
        "span",
        `status-badge ${safeStatus}`,
        STATUS_NAMES[safeStatus] ?? "Unknown"
    );
}

function showSystemMessage(message, type = "") {
    const element = $("system-message");

    element.textContent = message;
    element.className = `system-message ${type}`;
    element.hidden = !message;
}

function showLoginError(message) {
    const element = $("login-error");

    element.textContent = message;
    element.hidden = !message;
}

function setConnectionStatus(status, message) {
    const element = $("connection-status");

    element.className = `connection-badge ${status}`;
    element.textContent = message;
}

/* 2. API 통신 */

class ApiError extends Error {
    constructor(status, message) {
        super(message);
        this.name = "ApiError";
        this.status = status;
    }
}

async function apiRequest(path, options = {}) {
    const {
        auth = true,
        timeout = 20000,
        ...requestOptions
    } = options;

    const sessionId = state.sessionId;
    const headers = new Headers(requestOptions.headers);
    const controller = new AbortController();

    const sessionSignal = auth
        ? state.controller?.signal
        : null;

    const abortRequest = () => controller.abort();

    if (sessionSignal?.aborted) {
        controller.abort();
    }

    sessionSignal?.addEventListener(
        "abort",
        abortRequest,
        { once: true }
    );

    const timer = setTimeout(
        abortRequest,
        timeout
    );

    if (auth && state.token) {
        headers.set(
            "Authorization",
            `Bearer ${state.token}`
        );
    }

    if (requestOptions.body != null) {
        headers.set(
            "Content-Type",
            "application/json"
        );
    }

    try {
        const response = await fetch(
            `${API_BASE}${path}`,
            {
                ...requestOptions,
                headers,
                signal: controller.signal,
                cache: "no-store"
            }
        );

        if (
            auth &&
            sessionId !== state.sessionId
        ) {
            throw new DOMException(
                "Session changed",
                "AbortError"
            );
        }

        if (response.status === 401 && auth) {
            logout(
                "인증이 만료되었습니다. 다시 로그인해 주세요."
            );

            throw new ApiError(
                401,
                "인증이 만료되었습니다."
            );
        }

        if (!response.ok) {
            let message = `HTTP ${response.status}`;

            try {
                const body = await response.json();

                if (typeof body.detail === "string") {
                    message = body.detail;
                }
            } catch {
                // JSON 응답이 아닌 경우 기본 오류 사용
            }

            throw new ApiError(
                response.status,
                message
            );
        }

        return await response.json();

    } finally {
        clearTimeout(timer);

        sessionSignal?.removeEventListener(
            "abort",
            abortRequest
        );
    }
}

/* 3. 로그인 */

async function handleLogin(event) {
    event.preventDefault();

    const username = $("username").value.trim();
    const password = $("password").value;
    const button = $("login-button");

    if (button.disabled) {
        return;
    }

    showLoginError("");

    if (!username || !password) {
        showLoginError(
            "아이디와 비밀번호를 입력해 주세요."
        );
        return;
    }

    button.disabled = true;
    button.textContent = "접속 중...";

    try {
        const result = await apiRequest(
            "/auth/login",
            {
                method: "POST",
                auth: false,
                body: JSON.stringify({
                    username,
                    password
                })
            }
        );

        if (
            typeof result.access_token !== "string" ||
            !result.access_token ||
            !["viewer", "manager"].includes(result.role)
        ) {
            throw new Error(
                "올바르지 않은 로그인 응답입니다."
            );
        }

        state.sessionId += 1;
        state.controller = new AbortController();
        state.token = result.access_token;
        state.role = result.role;

        $("password").value = "";

        await openDashboard();

    } catch (error) {
        if (state.token) {
            logout();
        }

        if (error.status === 401) {
            showLoginError(
                "아이디 또는 비밀번호가 올바르지 않습니다."
            );
        } else {
            showLoginError(
                "서버에 접속하지 못했습니다. 다시 시도해 주세요."
            );
        }

    } finally {
        button.disabled = false;
        button.textContent = "시스템 접속";
    }
}

/* 4. 로그아웃 및 세션 정리 */

function logout(message = "") {
    state.sessionId += 1;

    state.controller?.abort();
    state.controller = null;

    if (state.eventSource) {
        state.eventSource.close();
        state.eventSource = null;
    }

    if (state.refreshTimer !== null) {
        clearInterval(state.refreshTimer);
        state.refreshTimer = null;
    }

    state.token = null;
    state.role = null;

    state.devices.clear();
    state.readings.clear();
    state.alerts.clear();
    state.commandHistory = [];
    CHART_THRESHOLDS = {};
setText("mqtt-prefix-sidebar", "-");
setText("mqtt-prefix-info", "-");
    pendingVentCommands.clear();
    chartRequestId += 1;
chartPoints = [];
clearSensorChart();

$("chart-device").value = "";
updateChartMetrics();

setText(
    "chart-empty",
    "표시할 장치를 선택하세요."
);

    [
    "room-grid",
    "device-table-body",
    "alert-list",
    "active-alert-list",
    "vent-grid",
    "command-table-body"

    ].forEach((id) => {
        $(id).replaceChildren();
    });

    [
        "total-count",
        "online-count",
        "stale-count",
        "offline-count",
        "alert-count",
        "last-update",
        "current-role",
        "control-permission",
        "chart-latest",
        "chart-min",
        "chart-max",
        "chart-average"
    ].forEach((id) => setText(id, "-"));

    $("password").value = "";

    showSystemMessage("");

    $("dashboard").hidden = true;
    $("login-screen").hidden = false;

    showLoginError(message);

    $("username").focus();
}

/* 5. 대시보드 진입 */

async function openDashboard() {
    const sessionId = state.sessionId;

    $("login-screen").hidden = true;
    $("dashboard").hidden = false;

    setText(
        "current-role",
        state.role.toUpperCase()
    );

    setText(
        "control-permission",
        state.role === "manager"
            ? "MANAGER · 제어 가능"
            : "VIEWER · 조회 전용"
    );

    setConnectionStatus(
        "connecting",
        "API 연결 중"
    );

    showSystemMessage("");
    updateClock();

    await refreshDashboard();

    if (
        sessionId !== state.sessionId ||
        !state.token
    ) {
        return;
    }

    startRefreshTimer();
    startEventStream();

    window.scrollTo(0, 0);
}

/* 6. 장치 정보 조회 */

async function loadDevices() {
    const sessionId = state.sessionId;

    const devices = await apiRequest("/devices");

    if (
        sessionId !== state.sessionId ||
        !state.token
    ) {
        return;
    }

    if (!Array.isArray(devices)) {
        throw new Error(
            "장치 목록 응답 형식 오류"
        );
    }

    state.devices = new Map(
        devices.map((device) => [
            device.device_id,
            device
        ])
    );

    renderSummary();
updateRoomFilter();

await loadLatestReadings();

if (
    sessionId !== state.sessionId ||
    !state.token
) {
    return;
}

setText(
    "last-update",
    formatTime(Date.now())
);
}

/* 7. 종합 현황 */

function renderSummary() {
    const devices = [...state.devices.values()];

    setText("total-count", devices.length);

    for (const status of [
        "online",
        "stale",
        "offline"
    ]) {
        const count = devices.filter(
            (device) => device.status === status
        ).length;

        setText(`${status}-count`, count);
    }
}

/* 8. 장치 상태 테이블 */

function renderDeviceTable() {
    const tbody = $("device-table-body");
    const filter = $("device-status-filter").value;

    const devices = [...state.devices.values()]
        .filter(
            (device) =>
                !filter || device.status === filter
        )
        .sort(
            (a, b) =>
                a.room.localeCompare(b.room) ||
                a.device_id.localeCompare(b.device_id)
        );

    const fragment = document.createDocumentFragment();

    for (const device of devices) {
        const row = document.createElement("tr");

        row.append(
            createElement(
                "td", "", device.device_id
            ),
            createElement(
                "td", "",
                SENSOR_NAMES[device.type] ?? device.type
            ),
            createElement(
                "td", "", device.room
            )
        );

        const statusCell = document.createElement("td");

        statusCell.append(
            createStatusBadge(device.status)
        );

        row.append(
            statusCell,
            createElement(
    "td",
    "",
    (() => {
        const display = getSensorDisplay(
            device,
            state.readings.get(device.device_id)
        );

        return `${display.value} ${display.unit}`.trim();
    })()
),
            createElement(
                "td", "",
                formatTime(device.last_seen)
            )
        );

        fragment.append(row);
    }

    if (devices.length === 0) {
        const row = document.createElement("tr");

        const cell = createElement(
            "td",
            "empty-state",
            "표시할 장치가 없습니다."
        );

        cell.colSpan = 6;

        row.append(cell);
        fragment.append(row);
    }

    tbody.replaceChildren(fragment);
}

/* 9. 공간 필터 */

function updateRoomFilter() {
    const select = $("room-filter");
    const previous = select.value;

    const rooms = [
        ...new Set(
            [...state.devices.values()]
                .map((device) => device.room)
        )
    ].sort();

    const options = [
        new Option("전체 공간", "")
    ];

    for (const room of rooms) {
        options.push(new Option(room, room));
    }

    select.replaceChildren(...options);

    select.value = rooms.includes(previous)
        ? previous
        : "";
}

/* 10. API 상태 및 주기적 갱신 */

let refreshingSession = null;

async function refreshDashboard() {
    const sessionId = state.sessionId;

    if (
        !state.token ||
        refreshingSession === sessionId
    ) {
        return;
    }

    refreshingSession = sessionId;

    try {
        const health = await apiRequest(
            "/health",
            {
                auth: false,
                timeout: 5000
            }
        );

        if (
            sessionId !== state.sessionId ||
            !state.token
        ) {
            return;
        }

        if (health.status !== "ok") {
            throw new Error("Health check failed");
        }

        setText("api-status", "정상 · OK");

        await loadDevices();

        if (
            sessionId !== state.sessionId ||
            !state.token
        ) {
            return;
        }

        setConnectionStatus(
            "connected",
            "API 연결 정상"
        );

        showSystemMessage("");

    } catch (error) {
        if (
            sessionId !== state.sessionId ||
            !state.token
        ) {
            return;
        }

        setText("api-status", "연결 오류");

        setConnectionStatus(
            "disconnected",
            "연결 오류"
        );

        showSystemMessage(
            "서버 연결에 문제가 있습니다. 자동으로 다시 시도합니다.",
            "error"
        );

    } finally {
        if (refreshingSession === sessionId) {
            refreshingSession = null;
        }
    }
}

function startRefreshTimer() {
    if (state.refreshTimer !== null) {
        clearInterval(state.refreshTimer);
    }

    let refreshRunning = false;

    loadDashboardConfig();
    updateChartDevices();
    loadActiveAlerts();
    renderVentCards();
    renderCommandHistory();

    state.refreshTimer = setInterval(async () => {
        if (!state.token || refreshRunning) return;

        const sessionId = state.sessionId;

        refreshRunning = true;

        try {
            await refreshDashboard();

            if (
                !state.token ||
                sessionId !== state.sessionId
            ) return;

            updateChartDevices();

            await Promise.all([
                loadAlerts(),
                loadActiveAlerts(),
                refreshChart()
            ]);

            if (
                !state.token ||
                sessionId !== state.sessionId
            ) return;

            renderVentCards();

        } catch (error) {
            if (sessionId === state.sessionId) {
                console.warn(
                    "[Refresh] Update failed",
                    error
                );
            }

        } finally {
            refreshRunning = false;
        }

    }, 5000);
}

/* 11. 메뉴 이동 */

function initializeNavigation() {
    const links = document.querySelectorAll(
        ".nav-link"
    );

    links.forEach((link) => {
        link.addEventListener("click", () => {
            links.forEach((item) => {
                item.classList.remove("active");
            });

            link.classList.add("active");
        });
    });
}

/* 12. 초기 실행 */

function initialize() {
        $("chart-device").addEventListener(
    "change",
    () => {
        updateChartMetrics();
        loadChartData();
    }
);

$("chart-metric").addEventListener(
    "change",
    loadChartData
);

$("chart-range").addEventListener(
    "change",
    loadChartData
);
    $("login-form").addEventListener(
        "submit",
        handleLogin
    );

    $("logout-button").addEventListener(
        "click",
        () => logout()
    );

    $("device-status-filter").addEventListener(
        "change",
        renderDeviceTable
    );

    $("room-filter").addEventListener(
    "change",
    renderRoomCards
    );

$("alert-type-filter").addEventListener(
    "change",
    renderAlerts
);

    initializeNavigation();

    updateClock();

    setInterval(updateClock, 1000);
}

document.addEventListener(
    "DOMContentLoaded",
    initialize
);

/* ==================================================
   13. 센서 데이터 처리
   ================================================== */

function formatNumber(value, digits = 1) {
    if (
        typeof value !== "number" ||
        !Number.isFinite(value)
    ) {
        return "-";
    }

    return value.toLocaleString("ko-KR", {
        maximumFractionDigits: digits
    });
}

function getAcceleration(data) {
    if (!Array.isArray(data?.samples)) {
        return null;
    }

    const values = data.samples
        .filter(sample =>
            Array.isArray(sample) &&
            sample.length >= 3 &&
            sample.slice(0, 3).every(Number.isFinite)
        )
        .map(sample =>
            Math.hypot(
                sample[0],
                sample[1],
                sample[2]
            )
        );

    return values.length
        ? Math.max(...values)
        : null;
}

function getSensorDisplay(device, reading) {
    const data = reading?.data;

    if (!data) {
        return {
            value: "-",
            unit: "",
            detail: "수신 데이터 없음",
            danger: false
        };
    }

    switch (device.type) {

        case "env":
            return {
                value: formatNumber(data.temperature),
                unit: "°C",
                detail:
                    `습도 ${formatNumber(data.humidity)} %`,
                danger: data.temperature >= 30
            };

        case "co2":
            return {
                value: formatNumber(data.co2, 0),
                unit: "ppm",
                detail: "이산화탄소 농도",
                danger: data.co2 >= 2500
            };

        case "occupancy":
            return {
                value:
                    `${formatNumber(data.count, 0)} / ` +
                    `${formatNumber(data.capacity, 0)}`,
                unit: "명",
                detail: "현재 인원 / 최대 수용 인원",
                danger: data.count > data.capacity
            };

        case "power":
            return {
                value: formatNumber(data.power),
                unit: "W",
                detail:
                    `누적 에너지: ${formatNumber(data.energy, 3)}`,
                danger: data.power >= 600
            };

        case "door":
            return {
                value:
                    data.state === "open"
                        ? "열림"
                        : data.state === "closed"
                            ? "닫힘"
                            : "-",
                unit: "",
                detail: "출입문 상태",
                danger: false
            };

        case "imu": {
            const acceleration = getAcceleration(data);

            return {
                value: formatNumber(acceleration, 2),
                unit: "g",
                detail:
                    `배치 최대 가속도 · ${formatNumber(data.hz, 0)} Hz`,
                danger:
                    acceleration !== null &&
                    acceleration >= 2.5
            };
        }

        case "vent":
            return {
                value:
                    data.state === "on"
                        ? "ON"
                        : data.state === "off"
                            ? "OFF"
                            : "-",
                unit: "",
                detail:
                    `소비 전력 ${formatNumber(data.power)} W`,
                danger: false
            };

        default:
            return {
                value: "-",
                unit: "",
                detail: "기타 센서",
                danger: false
            };
    }
}


/* ==================================================
   14. 최신 센서 데이터 조회
   ================================================== */

function rememberReading(reading) {
    if (
        !reading ||
        typeof reading.device_id !== "string" ||
        !Number.isFinite(reading.received_at) ||
        !reading.data
    ) {
        return;
    }

    const previous = state.readings.get(
        reading.device_id
    );

    if (
        !previous ||
        reading.received_at > previous.received_at ||
        (
            reading.received_at === previous.received_at &&
            reading.seq >= previous.seq
        )
    ) {
        state.readings.set(
            reading.device_id,
            reading
        );
    }
}

async function loadLatestReading(device) {
    const sessionId = state.sessionId;

    if (device.last_seen == null) {
        return;
    }

    const cached = state.readings.get(device.device_id);
    if (cached && cached.received_at >= device.last_seen) {
        return;
    }

    // 서버의 마지막 수신 시각을 기준으로 조회한다.
    // 센서 자체의 시계 오차에는 영향을 받지 않는다.
    const from = Math.max(
        0,
        device.last_seen - 30000
    );

    const to = Date.now();

    if (from > to) {
        return;
    }

    let cursor = null;
    const visited = new Set();

    do {
        if (
            sessionId !== state.sessionId ||
            !state.token
        ) {
            return;
        }

        const params = new URLSearchParams({
            device_id: device.device_id,
            from: String(from),
            to: String(to),
            limit: "1000"
        });

        if (cursor !== null) {
            params.set("cursor", cursor);
        }

        const result = await apiRequest(
            `/readings?${params.toString()}`
        );

        if (
            sessionId !== state.sessionId ||
            !state.token
        ) {
            return;
        }

        if (!Array.isArray(result.items)) {
            throw new Error(
                "센서 데이터 응답 형식 오류"
            );
        }

        for (const reading of result.items) {
            rememberReading(reading);
        }

        cursor = result.next ?? null;

        if (cursor !== null) {
            if (
                typeof cursor !== "string" ||
                visited.has(cursor)
            ) {
                throw new Error(
                    "센서 페이지 커서 오류"
                );
            }

            visited.add(cursor);
        }

    } while (cursor !== null);
}

async function loadLatestReadings() {
    const sessionId = state.sessionId;
    const devices = [...state.devices.values()];

    let failed = 0;

    // 한 번에 최대 4대씩 조회하여 서버 부하를 제한한다.
    for (let i = 0; i < devices.length; i += 4) {

        if (
            sessionId !== state.sessionId ||
            !state.token
        ) {
            return;
        }

        const batch = devices.slice(i, i + 4);

        const results = await Promise.allSettled(
            batch.map(loadLatestReading)
        );

        failed += results.filter(
            result => result.status === "rejected"
        ).length;
    }

    if (
        sessionId !== state.sessionId ||
        !state.token
    ) {
        return;
    }

    renderRoomCards();
    renderDeviceTable();

    if (failed > 0) {
        showSystemMessage(
            `센서 ${failed}대의 조회에 실패했습니다. 다시 시도합니다.`,
            "error"
        );
    }
}


/* ==================================================
   15. 공간별 센서 카드
   ================================================== */

function renderRoomCards() {
    const container = $("room-grid");
    const selectedRoom = $("room-filter").value;
    const groups = new Map();

    for (const device of state.devices.values()) {

        if (
            selectedRoom &&
            device.room !== selectedRoom
        ) {
            continue;
        }

        if (!groups.has(device.room)) {
            groups.set(device.room, []);
        }

        groups.get(device.room).push(device);
    }

    const fragment = document.createDocumentFragment();

    const rooms = [...groups.entries()].sort(
        (a, b) => a[0].localeCompare(b[0])
    );

    for (const [room, devices] of rooms) {

        const card = createElement(
            "article",
            "room-card"
        );

        const header = createElement(
            "div",
            "room-header"
        );

        const title = createElement("div");

        const onlineCount = devices.filter(
            device => device.status === "online"
        ).length;

        title.append(
            createElement("h3", "", room),
            createElement(
                "p",
                "room-meta",
                `전체 ${devices.length}대 · 정상 ${onlineCount}대`
            )
        );

        const roomStatus = devices.some(
            device => device.status === "offline"
        )
            ? "offline"
            : devices.some(
                device => device.status === "stale"
            )
                ? "stale"
                : "online";

        header.append(
            title,
            createStatusBadge(roomStatus)
        );

        const grid = createElement(
            "div",
            "sensor-grid"
        );

        const sortedDevices = [...devices].sort(
            (a, b) =>
                a.type.localeCompare(b.type) ||
                a.device_id.localeCompare(b.device_id)
        );

        for (const device of sortedDevices) {

            const reading = state.readings.get(
                device.device_id
            );

            const display = getSensorDisplay(
                device,
                reading
            );

            const safeStatus = Object.hasOwn(
                STATUS_NAMES,
                device.status
            )
                ? device.status
                : "unknown";

            const sensor = createElement(
                "article",
                `sensor-card ${safeStatus}`
            );

            const sensorHeader = createElement(
                "div",
                "sensor-header"
            );

            sensorHeader.append(
                createElement(
                    "span",
                    "sensor-label",
                    SENSOR_NAMES[device.type] ??
                        device.type
                ),
                createStatusBadge(device.status)
            );

            const value = createElement(
                "div",
                display.danger
                    ? "sensor-value danger"
                    : "sensor-value",
                display.value
            );

            if (display.unit) {
                value.append(
                    createElement(
                        "span",
                        "sensor-unit",
                        ` ${display.unit}`
                    )
                );
            }

            sensor.append(
                sensorHeader,
                value,
                createElement(
                    "p",
                    "sensor-detail",
                    display.detail
                ),
                createElement(
                    "p",
                    "sensor-detail",
                    device.device_id
                ),
                createElement(
                    "p",
                    "sensor-detail",
                    `수신: ${formatTime(reading?.received_at)}`
                )
            );

            if (
                reading &&
                device.status !== "online"
            ) {
                sensor.append(
                    createElement(
                        "p",
                        "sensor-detail",
                        "마지막 수신값 · 현재 상태 확인 필요"
                    )
                );
            }

            grid.append(sensor);
        }

        card.append(header, grid);
        fragment.append(card);
    }

    if (rooms.length === 0) {
        fragment.append(
            createElement(
                "p",
                "empty-state",
                "표시할 공간이 없습니다."
            )
        );
    }

    container.replaceChildren(fragment);
}

/* ==================================================
   16. SSE 실시간 이벤트 스트리밍
   ================================================== */

function startEventStream() {

    if (!state.token) {
        return;
    }

    // 기존 연결 종료: 중복 SSE 연결 방지
    if (state.eventSource) {
        state.eventSource.close();
        state.eventSource = null;
    }

    const sessionId = state.sessionId;

    const params = new URLSearchParams({
        token: state.token
    });

    const source = new EventSource(
        `${API_BASE}/events?${params.toString()}`
    );

    state.eventSource = source;

    function isCurrentSession() {
        return (
            sessionId === state.sessionId &&
            state.eventSource === source &&
            Boolean(state.token)
        );
    }

    // SSE 연결 성공
    source.onopen = () => {

        if (!isCurrentSession()) {
            source.close();
            return;
        }

        console.info("[SSE] Connected");
loadAlerts();
    };

    // 센서 측정값 수신
    source.addEventListener("reading", event => {

        if (!isCurrentSession()) {
            return;
        }

        try {
            const reading = JSON.parse(event.data);

            rememberReading(reading);

            renderRoomCards();
            renderDeviceTable();

            setText(
                "last-update",
                formatTime(Date.now())
            );

        } catch (error) {
            console.warn(
                "[SSE] Reading processing failed",
                error
            );
        }
    });

    // 장치 상태 변경 수신
    source.addEventListener("status", event => {

        if (!isCurrentSession()) {
            return;
        }

        try {
            const device = JSON.parse(event.data);

            if (
                typeof device.device_id !== "string" ||
                !Object.hasOwn(
                    STATUS_NAMES,
                    device.status
                )
            ) {
                return;
            }

            const previous =
                state.devices.get(device.device_id);

            state.devices.set(
                device.device_id,
                {
                    ...previous,
                    ...device
                }
            );

            renderSummary();
            updateRoomFilter();
            renderRoomCards();
            renderDeviceTable();

            setText(
                "last-update",
                formatTime(Date.now())
            );

        } catch (error) {
            console.warn(
                "[SSE] Status processing failed",
                error
            );
        }
    });

    // 이상 상황 경보 수신

    source.addEventListener("alert", event => {
        if (!isCurrentSession()) {
            return;
        }

        try {
            const alert = JSON.parse(event.data);

            if (
                !alert ||
                alert.alert_id == null ||
                typeof alert.type !== "string" ||
                typeof alert.device_id !== "string" ||
                typeof alert.room !== "string" ||
                typeof alert.message !== "string" ||
                !Number.isFinite(alert.created_at)
            ) {
                return;
            }

            state.alerts.set(
                String(alert.alert_id),
                alert
            );

            renderSummary();
            renderAlerts();
            loadActiveAlerts();

            setText(
                "last-update",
                formatTime(Date.now())
            );

        } catch (error) {
            console.warn(
                "[SSE] Alert processing failed",
                error
            );
        }
    });


    // 연결 오류 및 자동 재연결
    source.onerror = () => {

        if (!isCurrentSession()) {
            source.close();
            return;
        }

        console.warn(
            "[SSE] Connection interrupted"
        );

        // EventSource의 기본 자동 재연결 기능 사용
        // 기존 REST 조회는 계속 유지한다.
    };
}
/* ==================================================
   17. 이상 상황 경보 관리
   ================================================== */

const ALERT_NAMES = {
    overheat: "온도 초과",
    co2_high: "CO₂ 농도 초과",
    overload: "전력 과부하",
    over_capacity: "수용 인원 초과",
    door_open_long: "출입문 장시간 열림",
    fall: "낙상 감지"
};

function renderAlertCount() {
    const now = Date.now();
    const oneHourAgo = now - 60 * 60 * 1000;

    const count = Array.from(state.alerts.values())
        .filter(alert =>
            alert.created_at >= oneHourAgo &&
            alert.created_at <= now
        ).length;

    setText("alert-count", count);
}

function renderAlerts() {
    const container = $("alert-list");
    const filter = $("alert-type-filter").value;

    const alerts = Array.from(state.alerts.values())
        .filter(alert =>
            !filter || alert.type === filter
        )
        .sort((a, b) =>
            b.created_at - a.created_at
        );

    const fragment = document.createDocumentFragment();

    if (alerts.length === 0) {
        container.replaceChildren(
            createElement(
                "p",
                "empty-state",
                filter
                    ? "해당 종류의 경보가 없습니다."
                    : "발생한 이상 상황 경보가 없습니다."
            )
        );

        renderAlertCount();
        return;
    }

    for (const alert of alerts) {
        const item = createElement(
            "article",
            "alert-item"
        );

        const icon = createElement(
            "div",
            "alert-icon",
            "!"
        );

        const content = createElement(
            "div",
            "alert-content"
        );

        const title = createElement(
            "div",
            "alert-title",
            ALERT_NAMES[alert.type] ?? alert.type
        );

        const message = createElement(
            "div",
            "alert-message",
            alert.message
        );

        const meta = createElement(
            "div",
            "alert-meta",
            `공간: ${alert.room} · 장치: ${alert.device_id}`
        );

        const time = createElement(
            "div",
            "alert-time",
            formatTime(alert.created_at)
        );

        content.append(title, message, meta);
        item.append(icon, content, time);
        fragment.append(item);
    }

    container.replaceChildren(fragment);
    renderAlertCount();
}

let loadingAlertsSession = null;

async function loadAlerts() {
    if (!state.token) return;

    const sessionId = state.sessionId;

    if (loadingAlertsSession === sessionId) return;

    loadingAlertsSession = sessionId;

    try {
        const result = await apiRequest("/alerts", {
            timeout: 10000
        });

        if (
            sessionId !== state.sessionId ||
            !state.token
        ) return;

        if (!Array.isArray(result.items)) {
            throw new Error("Invalid alert response");
        }

        for (const alert of result.items) {
            if (alert.alert_id != null) {
                state.alerts.set(
                    String(alert.alert_id),
                    alert
                );
            }
        }

        renderAlerts();

    } catch (error) {
        if (
            sessionId !== state.sessionId ||
            !state.token
        ) return;

        console.warn("[Alerts] Loading failed", error);

        if (state.alerts.size === 0) {
            $("alert-list").replaceChildren(
                createElement(
                    "p",
                    "empty-state",
                    "경보 조회에 실패했습니다. 자동으로 다시 시도합니다."
                )
            );
        }

    } finally {
        if (loadingAlertsSession === sessionId) {
            loadingAlertsSession = null;
        }
    }
}
/* 현재 이상 상황 조회 및 표시 */

let loadingActiveAlertsSession = null;

function renderActiveAlerts(result) {
    const container = $("active-alert-list");
    const fragment = document.createDocumentFragment();

    const activeAlerts = result.items.filter(
        alert => alert.confirmed === true
    );

    const unavailable = result.unavailable;

    if (activeAlerts.length === 0) {
        const message = unavailable.length === 0
            ? "현재 감지된 이상 상황이 없습니다."
            : "확인 가능한 장치에서 활성 경보가 없습니다.";

        fragment.append(
            createElement(
                "div",
                "active-alert-normal",
                message
            )
        );
    }

    for (const alert of activeAlerts) {
        const item = createElement(
            "article",
            "alert-item active-alert-item"
        );

        const icon = createElement(
            "div",
            "alert-icon",
            "!"
        );

        const content = createElement(
            "div",
            "alert-content"
        );

        const title = createElement(
            "div",
            "alert-title",
            ALERT_NAMES[alert.type] ?? alert.type
        );

        const message = createElement(
            "div",
            "alert-message",
            alert.type === "fall"
                ? "최근 IMU 측정 구간에서 이상 가속도 감지"
                : "현재 이상 상황 감지 중"
        );

        const meta = createElement(
            "div",
            "alert-meta",
            `공간: ${alert.room} · 장치: ${alert.device_id}`
        );

        const time = createElement(
            "div",
            "alert-time",
            "발생 중"
        );

        content.append(title, message, meta);
        item.append(icon, content, time);
        fragment.append(item);
    }

    for (const device of unavailable) {
        const item = createElement(
            "div",
            "active-alert-unavailable"
        );

        item.append(
            createElement(
                "strong",
                "",
                "현재 이상 여부 확인 불가"
            ),
            createElement(
                "p",
                "",
                `${device.room} · ${device.device_id} · ${STATUS_NAMES[device.status] ?? device.status}`
            )
        );

        fragment.append(item);
    }

    container.replaceChildren(fragment);
}


async function loadActiveAlerts() {
    if (!state.token) return;

    const sessionId = state.sessionId;

    if (loadingActiveAlertsSession === sessionId) return;

    loadingActiveAlertsSession = sessionId;

    try {
        const result = await apiRequest("/alerts/active", {
            timeout: 10000
        });

        if (
            sessionId !== state.sessionId ||
            !state.token
        ) return;

        if (
            !Array.isArray(result.items) ||
            !Array.isArray(result.unavailable)
        ) {
            throw new Error("Invalid active alert response");
        }

        renderActiveAlerts(result);

    } catch (error) {
        if (
            sessionId !== state.sessionId ||
            !state.token
        ) return;

        console.warn("[Active Alerts] Loading failed", error);

        $("active-alert-list").replaceChildren(
            createElement(
                "div",
                "active-alert-unavailable",
                "현재 경보 상태를 확인할 수 없습니다. 자동으로 다시 시도합니다."
            )
        );

    } finally {
        if (loadingActiveAlertsSession === sessionId) {
            loadingActiveAlertsSession = null;
        }
    }
}

/* 센서 데이터 분석 - 측정 항목 정의 */

const CHART_METRICS = {
    env: [
        { key: "temperature", label: "온도", unit: "°C" },
        { key: "humidity", label: "습도", unit: "%" }
    ],
    co2: [
        { key: "co2", label: "CO₂ 농도", unit: "ppm" }
    ],
    occupancy: [
        { key: "count", label: "현재 인원", unit: "명" },
        { key: "capacity", label: "최대 수용 인원", unit: "명" }
    ],
    power: [
        { key: "power", label: "소비 전력", unit: "W" },
        { key: "energy", label: "누적 에너지", unit: "" }
    ],
    door: [
        { key: "state", label: "출입문 상태", unit: "" }
    ],
    imu: [
        { key: "accel_peak", label: "최대 가속도", unit: "g" },
        { key: "gyro_peak", label: "최대 각속도", unit: "°/s" }
    ],
    vent: [
        { key: "state", label: "작동 상태", unit: "" },
        { key: "power", label: "소비 전력", unit: "W" }
    ]
};


function updateChartDevices() {
    const select = $("chart-device");
    const previous = select.value;

    const devices = [...state.devices.values()]
        .filter(device => CHART_METRICS[device.type])
        .sort((a, b) =>
            a.room.localeCompare(b.room) ||
            a.device_id.localeCompare(b.device_id)
        );

    const fragment = document.createDocumentFragment();

    const placeholder = createElement(
        "option", "", "장치 선택"
    );

    placeholder.value = "";
    fragment.append(placeholder);

    for (const device of devices) {
        const option = createElement(
            "option",
            "",
            `${device.device_id} · ${device.room} · ${SENSOR_NAMES[device.type] ?? device.type}`
        );

        option.value = device.device_id;
        fragment.append(option);
    }

    select.replaceChildren(fragment);

    if (devices.some(d => d.device_id === previous)) {
        select.value = previous;
    } else {
        select.value = "";
    }

    updateChartMetrics();
}


function updateChartMetrics() {
    const device = state.devices.get(
        $("chart-device").value
    );

    const select = $("chart-metric");
    const previous = select.value;

    const metrics = device
        ? CHART_METRICS[device.type] ?? []
        : [];

    const fragment = document.createDocumentFragment();

    const placeholder = createElement(
        "option", "", "항목 선택"
    );

    placeholder.value = "";
    fragment.append(placeholder);

    for (const metric of metrics) {
        const label = metric.unit
            ? `${metric.label} (${metric.unit})`
            : metric.label;

        const option = createElement(
            "option", "", label
        );

        option.value = metric.key;
        fragment.append(option);
    }

    select.replaceChildren(fragment);

    if (metrics.some(m => m.key === previous)) {
        select.value = previous;
    } else {
        select.value = metrics[0]?.key ?? "";
    }

    select.disabled = metrics.length === 0;
}

/* 센서 데이터 분석 - 데이터 조회 및 통계 */

let chartRequestId = 0;
let chartPoints = [];


function resetChartSummary() {
    [
        "chart-latest",
        "chart-min",
        "chart-max",
        "chart-average"
    ].forEach(id => setText(id, "-"));
}


function getChartValue(reading, metric) {
    const data = reading.data;

    if (!data) {
        return null;
    }

    // 출입문 및 환기 장치 상태
    if (metric === "state") {
        if (
            data.state === "open" ||
            data.state === "on"
        ) {
            return 1;
        }

        if (
            data.state === "closed" ||
            data.state === "off"
        ) {
            return 0;
        }

        return null;
    }

    // IMU 데이터 처리
    if (
        metric === "accel_peak" ||
        metric === "gyro_peak"
    ) {
        if (
            !Array.isArray(data.samples) ||
            data.samples.length === 0
        ) {
            return null;
        }

        const offset =
            metric === "accel_peak" ? 0 : 3;

        let peak = 0;

        for (const sample of data.samples) {
            if (
                !Array.isArray(sample) ||
                sample.length < 6 ||
                !sample.every(Number.isFinite)
            ) {
                return null;
            }

            const magnitude = Math.hypot(
                sample[offset],
                sample[offset + 1],
                sample[offset + 2]
            );

            peak = Math.max(peak, magnitude);
        }

        return peak;
    }

    const value = data[metric];

    return Number.isFinite(value)
        ? value
        : null;
}


function formatChartValue(value, metric, deviceType) {
    if (!Number.isFinite(value)) {
        return "-";
    }

    if (metric.key === "state") {
        if (deviceType === "door") {
            return value === 1 ? "열림" : "닫힘";
        }

        return value === 1 ? "작동 중" : "정지";
    }

    const formatted = value.toLocaleString(
        "ko-KR",
        {
            maximumFractionDigits: 2
        }
    );

    return metric.unit
        ? `${formatted} ${metric.unit}`
        : formatted;
}


function renderChartSummary(points, metric, deviceType) {
    if (points.length === 0) {
        resetChartSummary();
        return;
    }

    let min = Infinity;
    let max = -Infinity;
    let sum = 0;

    for (const point of points) {
        min = Math.min(min, point.value);
        max = Math.max(max, point.value);
        sum += point.value;
    }

    const latest = points[points.length - 1].value;
    const average = sum / points.length;

    setText(
        "chart-latest",
        formatChartValue(latest, metric, deviceType)
    );

    setText(
        "chart-min",
        formatChartValue(min, metric, deviceType)
    );

    setText(
        "chart-max",
        formatChartValue(max, metric, deviceType)
    );

    // 상태 데이터의 산술 평균은 표시하지 않는다.
    setText(
        "chart-average",
        metric.key === "state"
            ? "-"
            : formatChartValue(
                average,
                metric,
                deviceType
            )
    );
}


async function loadChartData({ silent = false } = {}) {
    const requestId = ++chartRequestId;
    const sessionId = state.sessionId;

    const deviceId = $("chart-device").value;
    const metricKey = $("chart-metric").value;
    const range = Number($("chart-range").value);

    const device = state.devices.get(deviceId);

    const metric = device
        ? CHART_METRICS[device.type]?.find(
            item => item.key === metricKey
        )
        : null;

    const isCurrent = () =>
        requestId === chartRequestId &&
        sessionId === state.sessionId &&
        Boolean(state.token);

    if (!silent) {
        chartPoints = [];
        resetChartSummary();
        clearSensorChart();
    }

    if (
        !state.token ||
        !device ||
        !metric ||
        !Number.isFinite(range) ||
        range <= 0
    ) {
        chartPoints = [];
        resetChartSummary();
        clearSensorChart();
        setText("chart-empty", "표시할 장치를 선택하세요.");
        return;
    }

    if (!silent) {
        setText("chart-empty", "센서 데이터를 불러오는 중입니다.");
    }

    const to = Date.now();
    const from = Math.max(0, to - range * 1000);

    const points = [];
    const visited = new Set();

    let cursor = null;

    try {
        do {
            if (!isCurrent()) {
                return;
            }

            const params = new URLSearchParams({
                device_id: deviceId,
                from: String(from),
                to: String(to),
                limit: "1000"
            });

            if (cursor !== null) {
                params.set("cursor", cursor);
            }

            const result = await apiRequest(
                `/readings?${params.toString()}`
            );

            if (!isCurrent()) {
                return;
            }

            if (!Array.isArray(result.items)) {
                throw new Error(
                    "센서 데이터 응답 형식 오류"
                );
            }

            for (const reading of result.items) {
                const value = getChartValue(
                    reading,
                    metricKey
                );

                if (
                    !Number.isFinite(value) ||
                    !Number.isFinite(reading.received_at)
                ) {
                    continue;
                }

                points.push({
                    seq: reading.seq,
                    time: reading.received_at,
                    value: value
                });
            }

            cursor = result.next ?? null;

            if (cursor !== null) {
                if (visited.has(cursor)) {
                    throw new Error(
                        "페이지네이션 커서 중복"
                    );
                }

                visited.add(cursor);
            }

        } while (cursor !== null);

        if (!isCurrent()) {
            return;
        }

        points.sort(
            (a, b) =>
                a.time - b.time ||
                a.seq - b.seq
        );

        chartPoints = points;

        renderChartSummary(
            chartPoints,
            metric,
            device.type
        );

        drawSensorChart(
    chartPoints,
    metric,
    device.type
);

        setText(
            "chart-empty",
            chartPoints.length > 0
                ? `센서 데이터 ${chartPoints.length.toLocaleString()}건 조회 완료`
                : "선택한 기간에 수집된 데이터가 없습니다."
        );

    } catch (error) {
        if (!isCurrent()) {
            return;
        }

        console.warn(
            "[Chart] Loading failed",
            error
        );

        chartPoints = [];
resetChartSummary();
clearSensorChart();

        setText(
            "chart-empty",
            "센서 데이터 조회에 실패했습니다. 다시 선택해 주세요."
        );
    }
}

/* 센서 데이터 분석 - Canvas 그래프 */

let CHART_THRESHOLDS = {};

let chartRenderInfo = null;


function clearSensorChart() {
    chartRenderInfo = null;

    const canvas = $("sensor-chart");
    const ctx = canvas.getContext("2d");

    ctx.clearRect(
        0, 0, canvas.width, canvas.height
    );

    canvas.style.display = "none";
    $("chart-empty").hidden = false;
}


function drawSensorChart(
    points,
    metric,
    deviceType
) {
    if (points.length === 0) {
        clearSensorChart();
        return;
    }

    chartRenderInfo = {
        points,
        metric,
        deviceType
    };

    const canvas = $("sensor-chart");
    const empty = $("chart-empty");

    canvas.style.display = "block";
    empty.hidden = true;

    const width = Math.max(
        1,
        canvas.parentElement.clientWidth
    );

    const height = 340;
    const dpr = window.devicePixelRatio || 1;

    canvas.style.width = "100%";
    canvas.style.height = `${height}px`;

    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);

    const ctx = canvas.getContext("2d");

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const padding = {
        top: 35,
        right: 24,
        bottom: 65,
        left: 70
    };

    const plotWidth =
        width - padding.left - padding.right;

    const plotHeight =
        height - padding.top - padding.bottom;

    if (plotWidth <= 0) {
        return;
    }

    const bottom = padding.top + plotHeight;

    const isState = metric.key === "state";

    const threshold = CHART_THRESHOLDS[
        `${deviceType}:${metric.key}`
    ];

    let min = Infinity;
    let max = -Infinity;

    for (const point of points) {
        min = Math.min(min, point.value);
        max = Math.max(max, point.value);
    }

    if (isState) {
        min = 0;
        max = 1;
    } else {
        const margin = Math.max(
            (max - min) * 0.15,
            Math.abs(max) * 0.02,
            0.1
        );

        min -= margin;
        max += margin;

        if (metric.key !== "temperature") {
            min = Math.max(0, min);
        }
    }

    const start = points[0].time;

    const end = Math.max(
        start + 1,
        points[points.length - 1].time
    );

    const x = time =>
        padding.left +
        ((time - start) / (end - start))
        * plotWidth;

    const y = value =>
        bottom -
        ((value - min) / (max - min))
        * plotHeight;

    // Y축 및 수평 격자

    ctx.font = "11px sans-serif";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";

    const yTicks = isState ? 1 : 5;

    for (let i = 0; i <= yTicks; i++) {
        const value =
            min + (max - min) * i / yTicks;

        const py = y(value);

        ctx.strokeStyle = "#303b50";
        ctx.lineWidth = 1;

        ctx.beginPath();
        ctx.moveTo(padding.left, py);
        ctx.lineTo(width - padding.right, py);
        ctx.stroke();

        ctx.fillStyle = "#94a3b8";

        const label = isState
            ? formatChartValue(
                value, metric, deviceType
            )
            : Number(value.toFixed(2))
                .toLocaleString("ko-KR");

        ctx.fillText(
            label,
            padding.left - 10,
            py
        );
    }

    // X축 시간 표시

    ctx.textAlign = "center";
    ctx.textBaseline = "top";

    const xTicks = points.length === 1
        ? 0
        : Math.min(
            5,
            Math.max(1, Math.floor(plotWidth / 80))
        );

    for (let i = 0; i <= xTicks; i++) {
        const time = xTicks === 0
            ? start
            : start + (end - start) * i / xTicks;

        const px = x(time);

        ctx.strokeStyle = "#263247";

        ctx.beginPath();
        ctx.moveTo(px, padding.top);
        ctx.lineTo(px, bottom);
        ctx.stroke();

        ctx.fillStyle = "#94a3b8";

        ctx.fillText(
            new Date(time).toLocaleTimeString(
                "ko-KR",
                {
                    hour: "2-digit",
                    minute: "2-digit",
                    second: "2-digit",
                    hour12: false
                }
            ),
            px,
            bottom + 12
        );
    }

    // 측정 항목 및 단위

    ctx.fillStyle = "#cbd5e1";
    ctx.font = "12px sans-serif";
    ctx.textAlign = "left";

    ctx.fillText(
        metric.unit
            ? `${metric.label} (${metric.unit})`
            : metric.label,
        padding.left,
        8
    );

    // 경보 임계값 표시

    if (
        Number.isFinite(threshold) &&
        threshold >= min &&
        threshold <= max
    ) {
        const py = y(threshold);

        ctx.save();
        ctx.setLineDash([6, 4]);
        ctx.strokeStyle = "#f87171";
        ctx.lineWidth = 1.5;

        ctx.beginPath();
        ctx.moveTo(padding.left, py);
        ctx.lineTo(width - padding.right, py);
        ctx.stroke();

        ctx.restore();

        ctx.fillStyle = "#f87171";
        ctx.textAlign = "right";

        ctx.fillText(
            `경보 기준 ${threshold} ${metric.unit}`,
            width - padding.right,
            Math.max(18, py - 16)
        );
    }

    // 그래프 영역 밖으로 그려지지 않도록 제한

    ctx.save();

    ctx.beginPath();
    ctx.rect(
        padding.left - 2,
        padding.top - 2,
        plotWidth + 4,
        plotHeight + 4
    );
    ctx.clip();

    // 실제 측정값 선 그래프

    ctx.beginPath();

    points.forEach((point, index) => {
        const px = x(point.time);
        const py = y(point.value);

        if (index === 0) {
            ctx.moveTo(px, py);
        } else if (isState) {
            ctx.lineTo(
                px,
                y(points[index - 1].value)
            );
            ctx.lineTo(px, py);
        } else {
            ctx.lineTo(px, py);
        }
    });

    ctx.strokeStyle = "#82a6ff";
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke();

    // 마지막 측정값 강조

    const last = points[points.length - 1];

    ctx.beginPath();

    ctx.arc(
        x(last.time),
        y(last.value),
        3.5,
        0,
        Math.PI * 2
    );

    ctx.fillStyle = "#a5c8ff";
    ctx.fill();

    ctx.restore();

    // 하단 데이터 정보

    ctx.font = "11px sans-serif";
    ctx.fillStyle = "#94a3b8";
    ctx.textAlign = "center";

    ctx.fillText(
        `수집 데이터 ${points.length.toLocaleString("ko-KR")}건 · 서버 수신 시각 기준`,
        width / 2,
        height - 18
    );
}

/* 그래프 반응형 크기 조절 */

let chartResizeFrame = null;

window.addEventListener("resize", () => {
    if (chartResizeFrame !== null) {
        cancelAnimationFrame(chartResizeFrame);
    }

    chartResizeFrame = requestAnimationFrame(() => {
        chartResizeFrame = null;

        if (!state.token || !chartRenderInfo) {
            return;
        }

        drawSensorChart(
            chartRenderInfo.points,
            chartRenderInfo.metric,
            chartRenderInfo.deviceType
        );
    });
});

/* 센서 그래프 자동 갱신 */

let chartRefreshing = false;

async function refreshChart() {
    if (
        !state.token ||
        !$("chart-device").value ||
        chartRefreshing ||
        document.hidden
    ) {
        return;
    }

    chartRefreshing = true;

    try {
        await loadChartData({ silent: true });
    } finally {
        chartRefreshing = false;
    }
}
/* 환기 장치 모니터링 */

function renderVentCards() {
    const container = $("vent-grid");

    const vents = Array.from(state.devices.values())
        .filter(device => device.type === "vent");

    const fragment = document.createDocumentFragment();

    for (const device of vents) {
        const reading = state.readings.get(device.device_id);
        const data = reading?.data ?? {};
        const available = device.status === "online";

        const card = createElement("article", "vent-card");

        const header = createElement("div", "vent-header");

        header.append(
            createElement("h3", "", device.device_id),
            createStatusBadge(device.status)
        );

        const room = createElement(
            "p",
            "vent-info",
            `설치 공간: ${device.room}`
        );

        const running = data.state === "on";
        const known = data.state === "on" || data.state === "off";

        const status = createElement(
            "div",
            `vent-state ${available && running ? "on" : "off"}`,
            !available
                ? "상태 확인 불가"
                : !known
                    ? "수신 대기 중"
                    : running
                        ? "작동 중"
                        : "정지 상태"
        );

        const power = createElement(
            "p",
            "vent-info",
            `마지막 측정 전력: ${data.power ?? "-"} W`
        );

        const updated = createElement(
            "p",
            "vent-info",
            `마지막 수신: ${formatTime(device.last_seen)}`
        );

        card.append(header, room, status, power, updated);
        const actions = createElement("div", "vent-actions");

const pending = pendingVentCommands.has(device.device_id);

for (const action of ["on", "off"]) {
    const button = createElement(
        "button",
        `button vent-button vent-button-${action}`,
        action === "on" ? "작동 ON" : "정지 OFF"
    );

    button.type = "button";

    button.disabled =
        state.role !== "manager" ||
        !available ||
        pending;

    button.addEventListener("click", () => {
        sendVentCommand(device.device_id, action);
    });

    actions.append(button);
}

const permission = createElement(
    "p",
    "command-result",
    state.role !== "manager"
        ? "조회 전용 계정입니다. 제어 권한이 없습니다."
        : pending
            ? "명령 처리 중입니다. 잠시 기다려 주세요."
            : !available
                ? "장치 연결 상태를 확인해 주세요."
                : "환기 장치를 원격으로 제어할 수 있습니다."
);

card.append(actions, permission);
        fragment.append(card);
    }

    if (vents.length === 0) {
        fragment.append(
            createElement(
                "p",
                "empty-state",
                "등록된 환기 장치가 없습니다."
            )
        );
    }

    container.replaceChildren(fragment);
}
/* 환기 장치 원격 제어 */

const pendingVentCommands = new Map();

async function sendVentCommand(deviceId, action) {
    const device = state.devices.get(deviceId);

    if (
        !state.token ||
        state.role !== "manager" ||
        device?.type !== "vent" ||
        device.status !== "online" ||
        !["on", "off"].includes(action) ||
        pendingVentCommands.has(deviceId)
    ) {
        return;
    }

    const sessionId = state.sessionId;
    const requestId = crypto.randomUUID();
    const requestedAt = Date.now();

    pendingVentCommands.set(deviceId, requestId);

    renderVentCards();

    let result;

    try {
        result = await apiRequest(
            `/devices/${encodeURIComponent(deviceId)}/commands`,
            {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Idempotency-Key": requestId
                },
                body: JSON.stringify({ action }),
                timeout: 20000
            }
        );
    } catch (error) {
        result = {
            result: "request_error",
            state: null
        };

        console.warn("[Vent] Command request failed", error);
    } finally {
        if (pendingVentCommands.get(deviceId) === requestId) {
            pendingVentCommands.delete(deviceId);
        }
    }

    if (
        sessionId !== state.sessionId ||
        !state.token
    ) {
        return;
    }

    state.commandHistory.unshift({
        deviceId,
        action,
        requestedAt,
        result: result?.result ?? "request_error",
        confirmedState: result?.state ?? null,
        cmdId: result?.cmd_id ?? null,
        elapsed: Date.now() - requestedAt
    });

    renderCommandHistory();
    renderVentCards();

    await refreshDashboard();

    if (sessionId === state.sessionId && state.token) {
        renderVentCards();
    }
}
function renderCommandHistory() {
    const container = $("command-table-body");

    const labels = {
        acked: "ACK 확인",
        state_confirmed: "상태 확인",
        failed: "제어 실패",
        request_error: "응답 확인 불가"
    };

    const fragment = document.createDocumentFragment();

    for (const command of state.commandHistory) {
        const row = document.createElement("tr");

        const values = [
            formatTime(command.requestedAt),
            command.deviceId,
            command.action.toUpperCase(),
            labels[command.result] ?? command.result,
            command.confirmedState?.toUpperCase() ?? "-",
            `${(command.elapsed / 1000).toFixed(2)}초`
        ];

        for (const value of values) {
            row.append(createElement("td", "", value));
        }

        fragment.append(row);
    }

    if (state.commandHistory.length === 0) {
        const row = document.createElement("tr");

        const cell = createElement(
            "td",
            "empty-state",
            "현재 세션의 제어 명령이 없습니다."
        );

        cell.colSpan = 6;

        row.append(cell);
        fragment.append(row);
    }

    container.replaceChildren(fragment);
}
/* 대시보드 설정 조회 */

async function loadDashboardConfig() {
    if (!state.token) return;

    const sessionId = state.sessionId;

    try {
        const config = await apiRequest(
            "/dashboard/config",
            { timeout: 10000 }
        );

        if (
            sessionId !== state.sessionId ||
            !state.token
        ) return;

        setText(
            "mqtt-prefix-sidebar",
            config.topic_prefix
        );

        setText(
            "mqtt-prefix-info",
            config.topic_prefix
        );

        CHART_THRESHOLDS = config.thresholds ?? {};

        if (chartRenderInfo) {
            drawSensorChart(
                chartRenderInfo.points,
                chartRenderInfo.metric,
                chartRenderInfo.deviceType
            );
        }

    } catch (error) {
        if (sessionId !== state.sessionId) return;

        console.warn(
            "[Config] Loading failed",
            error
        );
    }
}