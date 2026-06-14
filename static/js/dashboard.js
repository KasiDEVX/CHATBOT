// Animation function for counting up numbers
function animateValue(id, start, end, duration, suffix = "") {
    const obj = document.getElementById(id);
    if (!obj) return;
    const range = end - start;
    const minTimer = 50;
    let stepTime = Math.abs(Math.floor(duration / range));
    stepTime = Math.max(stepTime, minTimer);

    let startTime = new Date().getTime();
    let endTime = startTime + duration;
    let timer;

    function run() {
        let now = new Date().getTime();
        let remaining = Math.max((endTime - now) / duration, 0);
        let value = Math.round(end - (remaining * range));

        let formatted = suffix === "%" ? value.toFixed(1) : Math.floor(value);
        obj.innerHTML = formatted + suffix;

        if (value == end) {
            clearInterval(timer);
        }
    }

    timer = setInterval(run, stepTime);
    run();
}

// Initialize Charts with Obsidian Theme
Chart.defaults.color = '#94A3B8';
Chart.defaults.borderColor = 'rgba(255, 255, 255, 0.05)';
Chart.defaults.font.family = "'Fira Sans', sans-serif";

const scrollProgressEl = document.getElementById("scrollProgress");
const backToTopEl = document.getElementById("backToTop");
const toastStackEl = document.getElementById("toastStack");

function showToast(message, type = "success") {
    if (!toastStackEl) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = message;
    toastStackEl.appendChild(toast);

    setTimeout(() => {
        toast.style.opacity = "0";
        toast.style.transform = "translateY(-6px)";
        setTimeout(() => toast.remove(), 180);
    }, 2200);
}

function updateScrollProgress() {
    const scrollTop = window.scrollY || document.documentElement.scrollTop;
    const scrollHeight = document.documentElement.scrollHeight - window.innerHeight;
    const progress = scrollHeight > 0 ? (scrollTop / scrollHeight) * 100 : 0;

    if (scrollProgressEl) scrollProgressEl.style.width = `${progress}%`;
    if (backToTopEl) backToTopEl.classList.toggle("visible", scrollTop > 320);
}

let riskStudents = [];
let simulationChart = null;
let selectedStudentId = null;

async function apiFetch(url, options = {}) {
    const response = await window.fetch(url, {
        ...options,
        credentials: "same-origin",
        headers: {
            ...(options.headers || {}),
            "X-CSRF-Token": window.__csrf_token || "",
        },
    });
    if (response.status === 401) {
        window.location.href = "/login";
        throw new Error("Authentication required");
    }
    return response;
}

function escapeHtml(str) {
    if (str == null) return "";
    const div = document.createElement("div");
    div.textContent = String(str);
    return div.innerHTML;
}

function simulationBadgeClass(category) {
    const key = (category || "").toLowerCase();
    if (key === "critical") return "sim-critical";
    if (key === "high") return "sim-high";
    if (key === "moderate") return "sim-moderate";
    return "sim-low";
}

apiFetch('/risk_dashboard')
    .then(res => res.json())
    .then(data => {
        const s = data.summary;
        console.log("Data received:", data);

        
        // Animate Cards
        animateValue("totalStudents", 0, s.total_students, 1000);
        animateValue("lowPercent", 0, s.low_percentage, 1000, "%");
        animateValue("moderatePercent", 0, s.moderate_percentage, 1200, "%");
        animateValue("highPercent", 0, s.high_percentage, 1400, "%");

        // Set bullet widths
        setTimeout(() => {
            if(document.getElementById("lowFill")) document.getElementById("lowFill").style.width = s.low_percentage + "%";
            if(document.getElementById("modFill")) document.getElementById("modFill").style.width = s.moderate_percentage + "%";
            if(document.getElementById("highFill")) document.getElementById("highFill").style.width = s.high_percentage + "%";
        }, 100);


        const ctxPie = document.getElementById("riskPie").getContext('2d');
        const ctxBar = document.getElementById("riskBar").getContext('2d');

        // Risk colors
                const colors = {
            low: '#4CAF50',
            mod: '#FFC107',
            high: '#F44336',
            accent: '#3B82F6'
        };

        // Gradient fills for charts (Doughnut Pie Chart)
        const gradientPieLow = ctxPie.createLinearGradient(0, 0, 0, 300);
        gradientPieLow.addColorStop(0, 'rgba(76, 175, 80, 0.8)');
        gradientPieLow.addColorStop(1, 'rgba(76, 175, 80, 0.4)');

        const gradientPieMod = ctxPie.createLinearGradient(0, 0, 0, 300);
        gradientPieMod.addColorStop(0, 'rgba(255, 193, 7, 0.8)');
        gradientPieMod.addColorStop(1, 'rgba(255, 193, 7, 0.4)');

        const gradientPieHigh = ctxPie.createLinearGradient(0, 0, 0, 300);
        gradientPieHigh.addColorStop(0, 'rgba(244, 67, 54, 0.8)');
        gradientPieHigh.addColorStop(1, 'rgba(244, 67, 54, 0.4)');

        new Chart(ctxPie, {
            type: "doughnut",
            data: {
                labels: ["Low Risk", "Moderate Risk", "High Risk"],
                datasets: [{
                    data: [s.low_percentage, s.moderate_percentage, s.high_percentage],
                    backgroundColor: [colors.low, colors.mod, colors.high],
                    borderColor: 'transparent',
                    hoverBorderColor: colors.accent,
                    hoverBorderWidth: 3,
                    hoverOffset: 16
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: '50%',
                layout: {
                    padding: 20
                },
                plugins: {
                    legend: {
                        position: 'bottom',
                        labels: { padding: 18, usePointStyle: true, font: {family: 'Fira Sans', size: 13}, color: '#94A3B8' }
                    },
                    tooltip: {
                        backgroundColor: 'rgba(13, 17, 23, 0.95)',
                        borderColor: 'rgba(59, 130, 246, 0.3)',
                        borderWidth: 1,
                        padding: 14,
                        cornerRadius: 12,
                        titleFont: { size: 13, weight: '700' },
                        bodyFont: { size: 12 },
                        displayColors: true,
                        boxPadding: 6
                    }
                }
            }
        });

        // Bar Chart with gradient
        const gradientBarLow = ctxBar.createLinearGradient(0, 0, 0, 200);
        gradientBarLow.addColorStop(0, 'rgba(0, 230, 118, 0.7)');
        gradientBarLow.addColorStop(1, 'rgba(0, 230, 118, 0.3)');

        const gradientBarMod = ctxBar.createLinearGradient(0, 0, 0, 200);
        gradientBarMod.addColorStop(0, 'rgba(255, 171, 0, 0.7)');
        gradientBarMod.addColorStop(1, 'rgba(255, 171, 0, 0.3)');

        const gradientBarHigh = ctxBar.createLinearGradient(0, 0, 0, 200);
        gradientBarHigh.addColorStop(0, 'rgba(255, 82, 82, 0.7)');
        gradientBarHigh.addColorStop(1, 'rgba(255, 82, 82, 0.3)');

        
        new Chart(ctxBar, {
            type: "bar",
            data: {
                labels: ["Low", "Moderate", "High"],
                datasets: [{
                    label: "Students",
                    data: [s.low_risk, s.moderate_risk, s.high_risk],
                    backgroundColor: [colors.low, colors.mod, colors.high],
                    borderRadius: 8,
                    barThickness: 48
                }]
            },

            options: {
                responsive: true,
                animation: {
                    duration: 1000,
                    easing: 'easeOutQuart'
                },
                scales: {
                    y: {
                        beginAtZero: true,
                        grid: { color: 'rgba(255,255,255,0.05)' },
                        ticks: {
                            precision: 0,
                            font: { size: 11 }
                        }
                    },
                    x: {
                        grid: { display: false },
                        ticks: { font: { size: 11, weight: '600' } }
                    }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        backgroundColor: 'rgba(13, 17, 23, 0.95)',
                        borderColor: 'rgba(0, 212, 170, 0.2)',
                        borderWidth: 1,
                        titleFont: { size: 13, weight: '700', color: '#F8FAFC' },
                        bodyFont: { size: 12, color: '#CBD5E1' },
                        padding: 12,
                        cornerRadius: 10
                    }
                }
            }
        });

        // Update Insight Text
        const insightText = data.insights;
        if (data.insights) {
            document.getElementById("aiInsight").innerHTML = escapeHtml(insightText).replace(/\n/g, "<br>");
        } else {
            document.getElementById("aiInsight").innerText = "Insight unavailable.";
        }

        const students = data.detailed_results;
        riskStudents = students.slice();

        function renderTable(filter = "All", search = "") {
            const table = document.getElementById("studentTable");
            if (!table) return;
            table.innerHTML = "";

            const filterMap = { "All": "All", "Low": "Low", "Moderate": "High", "High": "Critical" };
            const mappedFilter = filterMap[filter] || filter;

            students
                .filter(s => mappedFilter === "All" || s.risk_category === mappedFilter)
                .filter(s => escapeHtml(s.name.toLowerCase()).includes(search.toLowerCase()))
                .forEach(s => {
                    const row = document.createElement("tr");

                    let badgeClass = 'badge-low';
                    if (s.risk_category === 'Critical') badgeClass = 'badge-high';
                    else if (s.risk_category === 'High') badgeClass = 'badge-mod';

                    const trendIcons = {
                        declining: '<span class="trend-badge trend-declining">&darr; Declining</span>',
                        improving: '<span class="trend-badge trend-improving">&uarr; Improving</span>',
                        fluctuating: '<span class="trend-badge trend-fluctuating">~ Fluctuating</span>',
                        stable: '<span class="trend-badge trend-stable">- Stable</span>'
                    };
                    const trendHtml = trendIcons[s.trend] || trendIcons.stable;

                    const reasonText = s.reasons && s.reasons.length > 0
                        ? s.reasons.join(' | ')
                        : 'No risk factors';

                    row.className = 'clickable-row';
                    row.setAttribute('data-id', s.student_id);
                    row.innerHTML = `
                                <td class="name-cell">${escapeHtml(s.name)}</td>
                                <td>${escapeHtml(s.department)}</td>
                                <td>${s.semester}</td>
                                <td>${trendHtml}</td>
                                <td>
                                    <span class="risk-badge-wrap">
                                        <span class="risk-badge ${badgeClass}">${escapeHtml(s.risk_category)}</span>
                                        <span class="reason-tooltip">${escapeHtml(reasonText)}</span>
                                    </span>
                                </td>
                            `;
                    row.addEventListener('click', () => openStudentModal(s.student_id));
                    table.appendChild(row);
                    if (window.lucide) lucide.createIcons();
                });

            if (!table.children.length) {
                table.innerHTML = '<tr><td class="table-empty" colspan="5">No students match your current filters.</td></tr>';
            }
        }

        renderTable();

        const riskFilterEl = document.getElementById("riskFilter");
        const searchInputEl = document.getElementById("searchInput");

        if (riskFilterEl) {
            riskFilterEl.addEventListener("change", e => {
                renderTable(e.target.value, searchInputEl ? searchInputEl.value : "");
            });
        }

        if (searchInputEl) {
            searchInputEl.addEventListener("input", e => {
                renderTable(riskFilterEl ? riskFilterEl.value : "All", e.target.value);
            });
        }

        setupSimulationStudents();
    });

// ====== Department Semester Analytics ======
let deptChart = null;

function renderDeptChart(deptData, deptName) {
    const ctx = document.getElementById("deptLineChart").getContext("2d");

    // Destroy previous chart instance
    if (deptChart) {
        deptChart.destroy();
    }

    deptChart = new Chart(ctx, {
        type: "line",
        data: {
            labels: deptData.semesters,
            datasets: [
                {
                    label: "Avg GPA",
                    data: deptData.gpas,
                    borderColor: "#3B82F6",
                    backgroundColor: "rgba(59, 130, 246, 0.2)",
                    fill: true,
                    tension: 0.4,
                    borderWidth: 2.5,
                    pointRadius: 5,
                    pointHoverRadius: 8,
                    pointBackgroundColor: "#3B82F6",
                    pointBorderColor: "#FFFFFF",
                    pointBorderWidth: 2,
                    yAxisID: "yGpa"
                },
                {
                    label: "Avg Attendance %",
                    data: deptData.attendances,
                    borderColor: "#F97316",
                    backgroundColor: "rgba(249, 115, 22, 0.2)",
                    fill: true,
                    tension: 0.4,
                    borderWidth: 2.5,
                    pointRadius: 5,
                    pointHoverRadius: 8,
                    pointBackgroundColor: "#F97316",
                    pointBorderColor: "#FFFFFF",
                    pointBorderWidth: 2,
                    yAxisID: "yAtt"
                }
            ]
        },
        options: {
            responsive: true,
            interaction: {
                mode: "index",
                intersect: false
            },
            animation: {
                duration: 1000,
                easing: 'easeOutQuart'
            },
            plugins: {
                legend: {
                    position: "bottom",
                    labels: {
                        padding: 16,
                        usePointStyle: true,
                        font: { size: 12, weight: '500' }
                    }
                },
                tooltip: {
                    backgroundColor: 'rgba(13, 17, 23, 0.95)',
                    borderColor: "rgba(0, 212, 170, 0.25)",
                    borderWidth: 1,
                    titleFont: { size: 13, weight: '700', color: '#F8FAFC' },
                    bodyFont: { size: 12, color: '#CBD5E1' },
                    padding: 12,
                    cornerRadius: 10
                }
            },
            scales: {
                yGpa: {
                    type: "linear",
                    position: "left",
                    beginAtZero: true,
                    max: 10,
                    title: {
                        display: true,
                        text: "GPA",
                        color: "#3B82F6",
                        font: { size: 11, weight: '600' }
                    },
                    grid: { color: 'rgba(255,255,255,0.05)' },
                    ticks: { color: "#475569", font: { size: 11 } }
                },
                yAtt: {
                    type: "linear",
                    position: "right",
                    beginAtZero: true,
                    max: 100,
                    title: {
                        display: true,
                        text: "Pass Rate %",
                        color: "#F97316",
                        font: { size: 11, weight: '600' }
                    },
                    grid: { drawOnChartArea: false },
                    ticks: { color: "#475569", font: { size: 11 } }
                },
                x: {
                    grid: { color: 'rgba(255,255,255,0.05)' },
                    ticks: { color: "#475569", font: { size: 11 } }
                }
            }
        }
    });
}

apiFetch("/department_analytics")
    .then(res => {
        if (!res.ok) {
            throw new Error("Server returned " + res.status);
        }
        return res.json();
    })
    .then(result => {
        console.log("Dept analytics response:", result);

        if (result.error) {
            document.getElementById("deptLoading").textContent = "Error: " + result.error;
            console.error("Dept analytics error:", result.error);
            return;
        }

        const selector = document.getElementById("deptSelector");
        selector.innerHTML = "";

        const depts = result.departments;
        const deptData = result.data;

        if (!depts || depts.length === 0) {
            selector.innerHTML = '<span class="dept-loading">No departments found.</span>';
            return;
        }

        depts.forEach((name, idx) => {
            const btn = document.createElement("button");
            btn.className = "dept-btn" + (idx === 0 ? " active" : "");
            btn.textContent = name;
            btn.addEventListener("click", () => {
                document.querySelectorAll(".dept-btn").forEach(b => b.classList.remove("active"));
                btn.classList.add("active");
                renderDeptChart(deptData[name], name);
            });
            selector.appendChild(btn);
        });

        // Render first department by default
        renderDeptChart(deptData[depts[0]], depts[0]);
    })
    .catch(err => {
        console.error("Dept analytics fetch failed:", err);
        const loadEl = document.getElementById("deptLoading");
        if (loadEl) loadEl.textContent = "Failed to load: " + err.message;
    });

// ====== Backlog Predictions ======
apiFetch("/backlog_predictions")
    .then(res => {
        if (!res.ok) throw new Error("Server returned " + res.status);
        return res.json();
    })
    .then(result => {
        console.log("Backlog predictions:", result);

        if (result.error) {
            console.error("Backlog error:", result.error);
            return;
        }

        const summary = result.summary;
        const predictions = result.predictions;

        // Animate summary counts
        animateValue("predictHigh", 0, summary.high_risk, 800);
        animateValue("predictMod", 0, summary.moderate_risk, 800);
        animateValue("predictLow", 0, summary.low_risk, 800);

        function renderPredictTable(filter = "All", search = "") {
            const table = document.getElementById("predictTable");
            table.innerHTML = "";

            predictions
                .filter(p => filter === "All" || p.risk === filter)
                .filter(p => escapeHtml(p.name.toLowerCase()).includes(search.toLowerCase()))
                .forEach(p => {
                    const row = document.createElement("tr");
                    row.className = 'clickable-row';

                    // Badge class
                    let badgeClass = "badge-low";
                    let barClass = "bar-low";
                    let pctColor = "var(--risk-low)";
                    if (p.risk === "High") {
                        badgeClass = "badge-high";
                        barClass = "bar-high";
                        pctColor = "var(--risk-high)";
                    } else if (p.risk === "Moderate") {
                        badgeClass = "badge-mod";
                        barClass = "bar-mod";
                        pctColor = "var(--risk-mod)";
                    }

                    // Declining GPA indicator
                    const decliningTag = p.declining_gpa
                        ? '<span class="gpa-declining">v declining</span>'
                        : '';

                    // Weak subjects
                    const weakHtml = p.weak_subjects.length > 0
                        ? `<span class="weak-subjects-list">${escapeHtml(p.weak_subjects.join(", "))}</span>`
                        : '<span style="color: var(--text-muted);">-</span>';

                    row.innerHTML = `
                        <td class="name-cell">${escapeHtml(p.name)}</td>
                        <td>${escapeHtml(p.department)}</td>
                        <td>${escapeHtml(String(p.latest_gpa))}${decliningTag}</td>
                        <td>${escapeHtml(String(p.cgpa || '-'))}</td>
                        <td style="text-align:center;">${p.total_arrears || 0}</td>
                        <td>${weakHtml}</td>
                        <td>
                            <div class="backlog-bar-wrap">
                                <div class="backlog-bar-bg">
                                    <div class="backlog-bar-fill ${barClass}" style="width: ${p.backlog_probability}%"></div>
                                </div>
                                <span class="backlog-pct" style="color: ${pctColor}">${p.backlog_probability}%</span>
                            </div>
                        </td>
                        <td><span class="risk-badge ${badgeClass}">${escapeHtml(p.risk)}</span></td>
                    `;
                    row.addEventListener('click', () => openStudentModal(p.student_id));
                    table.appendChild(row);
                    if (window.lucide) lucide.createIcons();
                });

            if (!table.children.length) {
                table.innerHTML = '<tr><td class="table-empty" colspan="8">No backlog predictions match your current filters.</td></tr>';
            }
        }

        renderPredictTable();

        document.getElementById("predictFilter").addEventListener("change", e => {
            renderPredictTable(e.target.value, document.getElementById("predictSearch").value);
        });

        document.getElementById("predictSearch").addEventListener("input", e => {
            renderPredictTable(document.getElementById("predictFilter").value, e.target.value);
        });
    })
    .catch(err => {
        console.error("Backlog predictions fetch failed:", err);
    });

function setupSimulationStudents() {
    const select = document.getElementById("simStudent");
    if (!select) return;

    select.innerHTML = "";
    if (!riskStudents.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "No students available";
        select.appendChild(opt);
        return;
    }

    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = "Select student";
    defOpt.disabled = true;
    defOpt.selected = true;
    select.appendChild(defOpt);

    riskStudents.forEach((student, idx) => {
        const opt = document.createElement("option");
        opt.value = student.student_id;
        opt.textContent = `${student.name} (${student.risk_category})`;
        select.appendChild(opt);
    });

    selectedStudentId = null;

    select.addEventListener("change", () => {
        selectedStudentId = Number(select.value);
    });
}

function extractSimulation(input) {
    const text = (input || "").toLowerCase();
    let attendanceChange = 0;
    let gpaChange = 0;
    let failuresChange = 0;

    const attendanceMatch = text.match(/attendance[^0-9+-]*([+-]?\d+(?:\.\d+)?)\s*%?/);
    if (attendanceMatch) {
        attendanceChange = Number(attendanceMatch[1]);
    } else if (text.includes("attendance")) {
        attendanceChange = 10;
    }

    const gpaMatch = text.match(/gpa[^0-9+-]*([+-]?\d+(?:\.\d+)?)/);
    if (gpaMatch) {
        gpaChange = Number(gpaMatch[1]);
    } else if (text.includes("gpa")) {
        gpaChange = 0.5;
    }

    const failureMatch = text.match(/(fail|arrear)[^0-9+-]*([+-]?\d+)/);
    if (failureMatch) {
        failuresChange = Number(failureMatch[2]);
    }

    return { attendanceChange, gpaChange, failuresChange };
}

function renderSimulationResult(data) {
    const simResult = document.getElementById("simResult");
    if (!simResult) return;

    const beforeClass = simulationBadgeClass(data.before.category);
    const afterClass = simulationBadgeClass(data.after.category);
    const impactClass = data.impact >= 0 ? "sim-impact-positive" : "sim-impact-negative";
    const impactSign = data.impact >= 0 ? "+" : "";

    simResult.innerHTML = `
        <h4 style="margin-bottom: 0.35rem;">Simulation Result: ${data.student.name}</h4>
        <p style="color: var(--text-secondary); margin-bottom: 0.8rem;">
            Risk moved from
            <span class="sim-badge ${beforeClass}">${data.before.category}</span>
            to
            <span class="sim-badge ${afterClass}">${data.after.category}</span>
        </p>
        <div class="sim-result-grid">
            <div class="sim-metric"><h5>Before Score</h5><p>${data.before.score.toFixed(1)}</p></div>
            <div class="sim-metric"><h5>After Score</h5><p>${data.after.score.toFixed(1)}</p></div>
            <div class="sim-metric"><h5>Impact</h5><p class="${impactClass}">${impactSign}${data.impact.toFixed(1)}</p></div>
            <div class="sim-metric"><h5>After GPA / Att</h5><p>${data.after.gpa.toFixed(2)} / ${data.after.attendance.toFixed(1)}%</p></div>
        </div>
        <div style="margin-top: 1rem; position: relative; height: 180px;">
            <canvas id="simCompareChart"></canvas>
        </div>
    `;

    const compareCtx = document.getElementById("simCompareChart");
    if (!compareCtx) return;

    if (simulationChart) simulationChart.destroy();
    simulationChart = new Chart(compareCtx, {
        type: "bar",
        data: {
            labels: ["Before", "After"],
            datasets: [{
                label: "Risk Score",
                data: [data.before.score, data.after.score],
                backgroundColor: ["rgba(244,67,54,0.6)", "rgba(76,175,80,0.6)"],
                borderRadius: 10,
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false }
            },
            scales: {
                y: { beginAtZero: true, max: 100 }
            }
        }
    });
}

function runSimulation({ gpaChange = 0, attendanceChange = 0, failuresChange = 0 } = {}) {
    const simStudentSelect = document.getElementById("simStudent");
    const simBtn = document.getElementById("runSimulationBtn");

    const studentId = selectedStudentId || Number(simStudentSelect ? simStudentSelect.value : 0);
    if (!studentId) {
        showToast("Please select a student for simulation.", "error");
        return;
    }

    if (simBtn) {
        simBtn.disabled = true;
        simBtn.classList.add("loading");
        simBtn.textContent = "Running";
    }

    apiFetch("/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            student_id: studentId,
            gpa_change: gpaChange,
            attendance_change: attendanceChange,
            failures_change: failuresChange,
        })
    })
        .then(res => res.json())
        .then(data => {
            if (data.error) {
                showToast(data.error, "error");
                return;
            }
            renderSimulationResult(data);
            showToast("Simulation completed.");
        })
        .catch(err => {
            console.error("simulate error", err);
            showToast("Simulation request failed.", "error");
        })
        .finally(() => {
            if (simBtn) {
                simBtn.disabled = false;
                simBtn.classList.remove("loading");
                simBtn.textContent = "Run Simulation";
            }
        });
}

function sendMessage() {
    const input = document.getElementById("chatInput");
    const chatBox = document.getElementById("chatBox");
    const message = input.value;

    if (!message) return;

    chatBox.innerHTML += `<div><b>You:</b> ${message}</div>`;

    apiFetch('/chat', {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: message })
    })
        .then(res => res.json())
        .then(data => {
            chatBox.innerHTML += `<div style="margin-top:8px;"><b>Assistant:</b> ${escapeHtml(data.reply)}</div>`;
            chatBox.scrollTop = chatBox.scrollHeight;
        });

    input.value = "";
}
function runQuery() {
    const input = document.getElementById("sqlInput");
    const question = input ? input.value.trim() : "";
    const output = document.getElementById("sqlOutput");
    const runBtn = document.getElementById("sqlRunBtn");

    if (!question) return;

    if (question.toLowerCase().includes("what if") || question.toLowerCase().includes("simulate")) {
        const parsed = extractSimulation(question);
        runSimulation({
            gpaChange: parsed.gpaChange,
            attendanceChange: parsed.attendanceChange,
            failuresChange: parsed.failuresChange,
        });
        return;
    }

    if (runBtn) {
        runBtn.disabled = true;
        runBtn.classList.add("loading");
        runBtn.textContent = "Running";
    }

    output.innerHTML = "<em>Processing query...</em>";

    apiFetch('/query', {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question })
    })
        .then(res => res.json())
        .then(data => {

            if (data.error) {
                output.innerHTML = `<p style="color:#ef4444;">${data.error}</p>`;
                showToast("Query failed.", "error");
                return;
            }

            let html = `
                        <div style="margin-bottom: 20px;">
                            <div class="sql-meta-row">
                                <p style="color:#22c55e; margin-bottom: 0;"><strong>Generated SQL:</strong></p>
                                <button class="copy-sql-btn" data-sql="${encodeURIComponent(data.generated_sql)}">Copy SQL</button>
                            </div>
                            <pre style="background:rgba(255,255,255,0.05); padding:10px; border-radius:10px; overflow-x: auto; font-family: 'Courier New', monospace;">${data.generated_sql}</pre>
                        </div>
                    `;

            // Display AI Explanation
            if (data.explanation) {
                html += `
                        <div class="sql-explanation">
                            <h4>
                                <i data-lucide="wand-2"></i> AI Explanation
                            </h4>
                            <p>${data.explanation}</p>
                        </div>
                        `;
            }

            if (data.results && data.results.length > 0) {
                html += `<p style="margin-bottom:10px;"><strong>Query Results:</strong></p>`;

                // Dynamically build table
                const headers = Object.keys(data.results[0]);

                let tableHtml = `
                        <div class="table-container" style="max-height: 400px; overflow-y: auto;">
                            <table class="student-table" style="width:100%;">
                                <thead style="position: sticky; top: 0; background: #0f172a; z-index: 10;">
                                    <tr>
                                        ${headers.map(h => `<th>${h.replace(/_/g, ' ').toUpperCase()}</th>`).join('')}
                                    </tr>
                                </thead>
                                <tbody>
                        `;

                data.results.forEach(row => {
                    tableHtml += `<tr>`;
                    headers.forEach(h => {
                        tableHtml += `<td>${row[h]}</td>`;
                    });
                    tableHtml += `</tr>`;
                });

                tableHtml += `
                                </tbody>
                            </table>
                        </div>
                        `;

                html += tableHtml;
            } else {
                html += `<p style="color: var(--text-muted); font-style: italic;">No results found for this query.</p>`;
            }

            output.innerHTML = html;
            if (window.lucide) window.lucide.createIcons();
            showToast("Query completed.");
        })
        .catch(err => {
            console.error(err);
            output.innerHTML = `<p style="color:#ef4444;">Server error: ${err.message}</p>`;
            showToast("Server error while running query.", "error");
        })
        .finally(() => {
            if (runBtn) {
                runBtn.disabled = false;
                runBtn.classList.remove("loading");
                runBtn.textContent = "Run";
            }
        });
}
// --- SQL Query Keyboard Shortcut ---
document.addEventListener('DOMContentLoaded', () => {
    const sqlInput = document.getElementById('sqlInput');
    if (sqlInput) {
        sqlInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                runQuery();
            }
        });
    }

    document.addEventListener("click", async (e) => {
        const copyBtn = e.target.closest(".copy-sql-btn");
        if (!copyBtn) return;

        const sql = decodeURIComponent(copyBtn.dataset.sql || "");
        if (!sql) return;

        try {
            await navigator.clipboard.writeText(sql);
            showToast("SQL copied to clipboard.");
        } catch (_err) {
            showToast("Could not copy SQL.", "error");
        }
    });

    document.addEventListener("keydown", (e) => {
        const activeTag = document.activeElement ? document.activeElement.tagName : "";
        const typingInField = activeTag === "INPUT" || activeTag === "TEXTAREA";

        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
            e.preventDefault();
            if (window.switchPanel) window.switchPanel('#section-sql');
            if (sqlInput) setTimeout(() => sqlInput.focus(), 300);
            showToast("Focused SQL chatbot.");
            return;
        }

        if (!typingInField && e.key === "/") {
            e.preventDefault();
            const searchInput = document.getElementById("searchInput");
            if (searchInput) {
                if (window.switchPanel) window.switchPanel('#section-students');
                setTimeout(() => searchInput.focus(), 300);
                showToast("Focused student search.");
            }
        }
    });

    const simGpa = document.getElementById("simGpa");
    const simAttendance = document.getElementById("simAttendance");
    const simFailures = document.getElementById("simFailures");
    const simGpaVal = document.getElementById("simGpaVal");
    const simAttendanceVal = document.getElementById("simAttendanceVal");
    const simFailuresVal = document.getElementById("simFailuresVal");
    const runSimulationBtn = document.getElementById("runSimulationBtn");

    const updateLabel = (el, out, suffix = "") => {
        if (!el || !out) return;
        const value = Number(el.value);
        out.textContent = `${value >= 0 ? "+" : ""}${value}${suffix}`;
    };

    if (simGpa) {
        updateLabel(simGpa, simGpaVal);
        simGpa.addEventListener("input", () => updateLabel(simGpa, simGpaVal));
    }
    if (simAttendance) {
        updateLabel(simAttendance, simAttendanceVal, "%");
        simAttendance.addEventListener("input", () => updateLabel(simAttendance, simAttendanceVal, "%"));
    }
    if (simFailures) {
        updateLabel(simFailures, simFailuresVal);
        simFailures.addEventListener("input", () => updateLabel(simFailures, simFailuresVal));
    }

    if (runSimulationBtn) {
        runSimulationBtn.addEventListener("click", () => {
            runSimulation({
                gpaChange: simGpa ? Number(simGpa.value) : 0,
                attendanceChange: simAttendance ? Number(simAttendance.value) : 0,
                failuresChange: simFailures ? Number(simFailures.value) : 0,
            });
        });
    }
});

// --- Sidebar Navigation ---

const themeToggle = document.getElementById('themeToggle');
const themeLabel = document.getElementById('themeLabel');

// Support function to safely swap lucide icons
function swapThemeIcon(iconName) {
    const currentIcon = document.getElementById('themeIcon');
    if (currentIcon) {
        const newIcon = document.createElement('i');
        newIcon.id = 'themeIcon';
        newIcon.setAttribute('data-lucide', iconName);
        currentIcon.parentNode.replaceChild(newIcon, currentIcon);
        if (window.lucide) window.lucide.createIcons();
    }
}

// Load saved theme preference
if (localStorage.getItem('theme') === 'light') {
    document.body.classList.add('light-mode');
    if (themeLabel) themeLabel.textContent = 'Light Mode';
    swapThemeIcon('sun');
    Chart.defaults.color = '#484f58';
    Chart.defaults.borderColor = 'rgba(0, 0, 0, 0.06)';
}

if (themeToggle) {
    themeToggle.addEventListener('click', () => {
        document.body.classList.toggle('light-mode');
        const isLight = document.body.classList.contains('light-mode');
        if (isLight) {
            if (themeLabel) themeLabel.textContent = 'Light Mode';
            swapThemeIcon('sun');
            Chart.defaults.color = '#484f58';
            Chart.defaults.borderColor = 'rgba(0, 0, 0, 0.06)';
            localStorage.setItem('theme', 'light');
        } else {
            if (themeLabel) themeLabel.textContent = 'Dark Mode';
            swapThemeIcon('moon');
            Chart.defaults.color = '#94A3B8';
            Chart.defaults.borderColor = 'rgba(255, 255, 255, 0.05)';
            localStorage.setItem('theme', 'dark');
        }
    });
}

const sidebar = document.getElementById('sidebar');
const hamburger = document.getElementById('hamburgerBtn');
const overlay = document.getElementById('sidebarOverlay');

if (hamburger && sidebar && overlay) {
    hamburger.addEventListener('click', () => {
        sidebar.classList.toggle('open');
        overlay.classList.toggle('show');
    });
    overlay.addEventListener('click', () => {
        sidebar.classList.remove('open');
        overlay.classList.remove('show');
    });
}

// Section navigation logic (single-screen mode)
const navLinks = document.querySelectorAll('.nav-item');
const screenSections = Array.from(document.querySelectorAll('.panel, .scroll-section'));
const kpiScreen = document.getElementById('section-kpis');
const navMenuEl = document.querySelector('.nav-menu');
let navSliderEl = null;

if (navMenuEl) {
    navSliderEl = document.createElement('span');
    navSliderEl.className = 'nav-slider';
    navMenuEl.prepend(navSliderEl);
}

function getNavTarget(link) {
    if (!link) return null;
    const href = link.getAttribute('href');
    if (href && href.startsWith('#')) return href;
    const target = link.getAttribute('data-target');
    if (target) return target.startsWith('#') ? target : `#${target}`;
    return null;
}

function setActiveNav(hash) {
    navLinks.forEach(n => n.classList.remove('active'));
    const activeLink = Array.from(navLinks).find(n => getNavTarget(n) === hash);
    if (activeLink) {
        activeLink.classList.add('active');
        if (navSliderEl && navMenuEl) {
            const itemRect = activeLink.getBoundingClientRect();
            const menuRect = navMenuEl.getBoundingClientRect();
            const left = itemRect.left - menuRect.left;
            navSliderEl.style.width = `${itemRect.width}px`;
            navSliderEl.style.transform = `translateX(${left}px)`;
            navSliderEl.style.opacity = '1';
        }
    } else if (navSliderEl) {
        navSliderEl.style.opacity = '0';
    }
}

function showScreen(targetHash) {
    const normalized = (targetHash && document.querySelector(targetHash))
        ? targetHash
        : '#section-home';

    const targetId = normalized.replace('#', '');
    screenSections.forEach(section => {
        section.style.display = section.id === targetId ? '' : 'none';
        section.classList.toggle('panel-active', section.id === targetId);
    });

    if (kpiScreen) {
        kpiScreen.style.display = normalized === '#section-dashboard' ? 'grid' : 'none';
    }

    setActiveNav(normalized);
    window.scrollTo({ top: 0, behavior: 'smooth' });
    if (window.location.hash !== normalized) {
        history.replaceState(null, '', normalized);
    }
    updateScrollProgress();
}

window.switchPanel = (targetId) => {
    showScreen(targetId);
    if (sidebar) sidebar.classList.remove('open');
    if (overlay) overlay.classList.remove('show');
};

window.addEventListener('resize', () => {
    const activeLink = document.querySelector('.nav-item.active');
    if (activeLink) {
        const activeTarget = getNavTarget(activeLink);
        if (activeTarget) setActiveNav(activeTarget);
    }
});

navLinks.forEach(link => {
    link.addEventListener('click', function (e) {
        if (this.id === 'themeToggle' || this.classList.contains('logout-btn')) return;
        const targetId = getNavTarget(this);
        if (!targetId) return;
        e.preventDefault();
        window.switchPanel(targetId);
    });
});

const goSimBtn = document.getElementById("goSimBtn");
if (goSimBtn) {
    goSimBtn.addEventListener("click", () => {
        window.switchPanel('#section-simulate');
        showToast("Opened What-If Simulator section.");
    });
}

const homeNavButtons = document.querySelectorAll('.home-nav-btn');
homeNavButtons.forEach(btn => {
    btn.addEventListener('click', () => {
        const target = btn.getAttribute('data-target');
        if (!target) return;
        window.switchPanel(target.startsWith('#') ? target : `#${target}`);
    });
});

// Admin Panel Modals
document.addEventListener('DOMContentLoaded', () => {
    // Faculty Modal
    const admOpenFacultyModalBtn = document.getElementById('admOpenFacultyModalBtn');
    const admFacultyModal = document.getElementById('admFacultyModal');
    const admCloseFacultyModalBtn = document.getElementById('admCloseFacultyModalBtn');
    const admCancelFacultyBtn = document.getElementById('admCancelFacultyBtn');

    if (admOpenFacultyModalBtn && admFacultyModal) {
        admOpenFacultyModalBtn.addEventListener('click', () => {
            admFacultyModal.style.display = 'flex';
        });
    }

    const closeFacultyModal = () => {
        if (admFacultyModal) admFacultyModal.style.display = 'none';
    };

    if (admCloseFacultyModalBtn) admCloseFacultyModalBtn.addEventListener('click', closeFacultyModal);
    if (admCancelFacultyBtn) admCancelFacultyBtn.addEventListener('click', closeFacultyModal);

    // Class Modal
    const admOpenClassModalBtn = document.getElementById('admOpenClassModalBtn');
    const admClassModal = document.getElementById('admClassModal');
    const admCloseClassModalBtn = document.getElementById('admCloseClassModalBtn');
    const admCancelClassBtn = document.getElementById('admCancelClassBtn');

    if (admOpenClassModalBtn && admClassModal) {
        admOpenClassModalBtn.addEventListener('click', () => {
            admClassModal.style.display = 'flex';
        });
    }

    const closeClassModal = () => {
        if (admClassModal) admClassModal.style.display = 'none';
    };

    if (admCloseClassModalBtn) admCloseClassModalBtn.addEventListener('click', closeClassModal);
    if (admCancelClassBtn) admCancelClassBtn.addEventListener('click', closeClassModal);
    
    // Close on outside click
    window.addEventListener('click', (e) => {
        if (e.target === admFacultyModal) {
            admFacultyModal.style.display = 'none';
        }
        if (e.target === admClassModal) {
            admClassModal.style.display = 'none';
        }
    });
});

// ====== Admin Panel (in-page) ======
if (window.IS_ADMIN) {
    let adminFaculty = [];
    let adminClasses = [];

    const adminEls = {
        facultyTableBody: document.getElementById("admFacultyTableBody"),
        classTableBody: document.getElementById("admClassTableBody"),
        facultyModal: document.getElementById("admFacultyModal"),
        classModal: document.getElementById("admClassModal"),
        facultyForm: document.getElementById("admFacultyForm"),
        classForm: document.getElementById("admClassForm"),
        classCheckboxes: document.getElementById("admClassCheckboxes"),
        facultyId: document.getElementById("admFacultyId"),
        facultyCode: document.getElementById("admFacultyCode"),
        facultyName: document.getElementById("admFacultyName"),
        facultyEmail: document.getElementById("admFacultyEmail"),
        facultyPassword: document.getElementById("admFacultyPassword"),
        facultyActive: document.getElementById("admFacultyActive"),
        facultyModalTitle: document.getElementById("admFacultyModalTitle"),
        passwordHint: document.getElementById("admPasswordHint"),
        classId: document.getElementById("admClassId"),
        className: document.getElementById("admClassName"),
    };

    function adminEndpoints() {
        return {
            facultyList: "/api/admin/faculty",
            facultyCreate: "/api/admin/faculty",
            facultyUpdate: (id) => `/api/admin/faculty/${id}`,
            facultyDelete: (id) => `/api/admin/faculty/${id}`,
            classesList: "/api/admin/classes",
            classesCreate: "/api/admin/classes",
        };
    }

    function renderAdminClassCheckboxes() {
        if (!adminEls.classCheckboxes) return;
        if (!adminClasses.length) {
            adminEls.classCheckboxes.innerHTML = '<p class="adm-loading-cell">No classes available. Add one first.</p>';
            return;
        }
        adminEls.classCheckboxes.innerHTML = adminClasses.map(c => `
            <label class="adm-checkbox-item">
                <input type="checkbox" value="${c.class_id}" data-name="${c.class_name || c.class_id}">
                <span>${c.class_name || c.class_id}</span>
            </label>
        `).join("");
    }

    function renderAdminClasses() {
        if (!adminEls.classTableBody) return;
        if (!adminClasses.length) {
            adminEls.classTableBody.innerHTML = '<tr><td colspan="2" class="adm-loading-cell">No classes found.</td></tr>';
            return;
        }
        adminEls.classTableBody.innerHTML = adminClasses.map(c => `
            <tr>
                <td><span class="adm-code">${c.class_id}</span></td>
                <td>${c.class_name || c.class_id}</td>
            </tr>
        `).join("");
    }

    function renderAdminFaculty() {
        if (!adminEls.facultyTableBody) return;
        if (!adminFaculty.length) {
            adminEls.facultyTableBody.innerHTML = '<tr><td colspan="6" class="adm-loading-cell">No faculty found.</td></tr>';
            return;
        }
        adminEls.facultyTableBody.innerHTML = adminFaculty.map(f => {
            const classIds = f.class_ids ? f.class_ids.split(",") : [];
            const classNames = f.class_names ? f.class_names.split(",") : [];
            const classes = classIds.length
                ? classIds.map((cid, i) => `<span class="adm-badge">${escapeHtml(classNames[i] || cid)} (${escapeHtml(cid)})</span>`).join("")
                : '<span class="adm-badge adm-badge-empty">None</span>';
            const statusBadge = f.is_active
                ? '<span class="adm-badge adm-badge-active">Active</span>'
                : '<span class="adm-badge adm-badge-inactive">Inactive</span>';
            return `
                <tr>
                    <td><span class="adm-code">${escapeHtml(f.faculty_code)}</span></td>
                    <td>${escapeHtml(f.name)}</td>
                    <td>${escapeHtml(f.email)}</td>
                    <td>${classes}</td>
                    <td>${statusBadge}</td>
                    <td>
                        <div class="adm-action-btns">
                            <button class="adm-action-btn" data-action="edit" data-id="${f.id}" title="Edit">
                                <i data-lucide="pencil"></i>
                            </button>
                            <button class="adm-action-btn adm-action-btn-danger" data-action="delete" data-id="${f.id}" title="Delete">
                                <i data-lucide="trash-2"></i>
                            </button>
                        </div>
                    </td>
                </tr>
            `;
        }).join("");
        if (window.lucide) window.lucide.createIcons();
    }

    function closeAdminFacultyModal() {
        if (adminEls.facultyModal) adminEls.facultyModal.style.display = "none";
    }

    function closeAdminClassModal() {
        if (adminEls.classModal) adminEls.classModal.style.display = "none";
    }

    function openAdminFacultyModal() {
        if (!adminEls.facultyModal || !adminEls.facultyForm) return;
        adminEls.facultyForm.reset();
        adminEls.facultyId.value = "";
        adminEls.facultyCode.disabled = false;
        adminEls.facultyPassword.required = true;
        adminEls.facultyModalTitle.innerHTML = '<i data-lucide="user-plus"></i> Add Faculty';
        adminEls.passwordHint.textContent = "(required for new)";
        renderAdminClassCheckboxes();
        adminEls.facultyModal.style.display = "flex";
        if (window.lucide) window.lucide.createIcons();
    }

    function openAdminEditModal(facultyId) {
        const user = adminFaculty.find(f => Number(f.id) === Number(facultyId));
        if (!user) {
            showToast("Faculty not found.", "error");
            return;
        }
        openAdminFacultyModal();
        adminEls.facultyId.value = user.id;
        adminEls.facultyCode.value = user.faculty_code || "";
        adminEls.facultyName.value = user.name || "";
        adminEls.facultyEmail.value = user.email || "";
        adminEls.facultyCode.disabled = true;
        adminEls.facultyPassword.required = false;
        adminEls.passwordHint.textContent = "(leave blank to keep current)";
        adminEls.facultyModalTitle.innerHTML = '<i data-lucide="pencil"></i> Edit Faculty';
        adminEls.facultyActive.checked = Boolean(user.is_active);

        const assigned = user.class_ids ? user.class_ids.split(",") : [];
        document.querySelectorAll("#admClassCheckboxes input[type='checkbox']").forEach(cb => {
            cb.checked = assigned.includes(cb.value);
        });
        if (window.lucide) window.lucide.createIcons();
    }

    async function loadAdminFaculty() {
        try {
            const res = await apiFetch(adminEndpoints().facultyList);
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || "Failed to load faculty");
            adminFaculty = data.faculty || [];
            renderAdminFaculty();
        } catch (err) {
            showToast(err.message || "Failed to load faculty.", "error");
        }
    }

    async function loadAdminClasses() {
        try {
            const res = await apiFetch(adminEndpoints().classesList);
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || "Failed to load classes");
            adminClasses = data.classes || [];
            renderAdminClasses();
            renderAdminClassCheckboxes();
        } catch (err) {
            showToast(err.message || "Failed to load classes.", "error");
        }
    }

    async function saveAdminFaculty(event) {
        event.preventDefault();
        const id = adminEls.facultyId.value;
        const payload = {
            faculty_code: adminEls.facultyCode.value.trim(),
            name: adminEls.facultyName.value.trim(),
            email: adminEls.facultyEmail.value.trim(),
            password: adminEls.facultyPassword.value,
            is_active: adminEls.facultyActive.checked,
            class_ids: Array.from(document.querySelectorAll("#admClassCheckboxes input:checked"))
                .map(cb => ({ class_id: cb.value, class_name: cb.dataset.name || cb.value })),
        };

        if (!id && !payload.password) {
            showToast("Password is required for new faculty.", "error");
            return;
        }

        if (id && !payload.password) {
            delete payload.password;
        }

        const url = id ? adminEndpoints().facultyUpdate(id) : adminEndpoints().facultyCreate;
        const method = id ? "PUT" : "POST";

        try {
            const res = await apiFetch(url, {
                method,
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || "Save failed");
            closeAdminFacultyModal();
            await loadAdminFaculty();
            showToast(id ? "Faculty updated." : "Faculty created.");
        } catch (err) {
            showToast(err.message || "Unable to save faculty.", "error");
        }
    }

    async function deleteAdminFaculty(facultyId) {
        const user = adminFaculty.find(f => Number(f.id) === Number(facultyId));
        const name = user ? user.name : "this faculty";
        if (!window.confirm(`Delete "${name}"?`)) return;
        try {
            const res = await apiFetch(adminEndpoints().facultyDelete(facultyId), { method: "DELETE" });
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || "Delete failed");
            await loadAdminFaculty();
            showToast("Faculty deleted.");
        } catch (err) {
            showToast(err.message || "Unable to delete faculty.", "error");
        }
    }

    async function saveAdminClass(event) {
        event.preventDefault();
        const payload = {
            class_id: adminEls.classId.value.trim(),
            class_name: adminEls.className.value.trim(),
        };
        if (!payload.class_id || !payload.class_name) {
            showToast("Class ID and Class Name are required.", "error");
            return;
        }
        try {
            const res = await apiFetch(adminEndpoints().classesCreate, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || "Create class failed");
            closeAdminClassModal();
            await loadAdminClasses();
            showToast("Class created.");
        } catch (err) {
            showToast(err.message || "Unable to create class.", "error");
        }
    }

    const openFacultyBtn = document.getElementById("admOpenFacultyModalBtn");
    const closeFacultyBtn = document.getElementById("admCloseFacultyModalBtn");
    const cancelFacultyBtn = document.getElementById("admCancelFacultyBtn");
    const openClassBtn = document.getElementById("admOpenClassModalBtn");
    const closeClassBtn = document.getElementById("admCloseClassModalBtn");
    const cancelClassBtn = document.getElementById("admCancelClassBtn");

    if (openFacultyBtn) openFacultyBtn.addEventListener("click", openAdminFacultyModal);
    if (closeFacultyBtn) closeFacultyBtn.addEventListener("click", closeAdminFacultyModal);
    if (cancelFacultyBtn) cancelFacultyBtn.addEventListener("click", closeAdminFacultyModal);
    if (openClassBtn) {
        openClassBtn.addEventListener("click", () => {
            if (adminEls.classForm) adminEls.classForm.reset();
            if (adminEls.classModal) adminEls.classModal.style.display = "flex";
        });
    }
    if (closeClassBtn) closeClassBtn.addEventListener("click", closeAdminClassModal);
    if (cancelClassBtn) cancelClassBtn.addEventListener("click", closeAdminClassModal);
    if (adminEls.facultyForm) adminEls.facultyForm.addEventListener("submit", saveAdminFaculty);
    if (adminEls.classForm) adminEls.classForm.addEventListener("submit", saveAdminClass);

    if (adminEls.facultyTableBody) {
        adminEls.facultyTableBody.addEventListener("click", (event) => {
            const btn = event.target.closest("button[data-action]");
            if (!btn) return;
            const id = Number(btn.dataset.id);
            const action = btn.dataset.action;
            if (action === "edit") openAdminEditModal(id);
            if (action === "delete") deleteAdminFaculty(id);
        });
    }

    [adminEls.facultyModal, adminEls.classModal].forEach(modal => {
        if (!modal) return;
        modal.addEventListener("click", (event) => {
            if (event.target === modal) modal.style.display = "none";
        });
    });

    loadAdminClasses();
    loadAdminFaculty();
}

window.addEventListener('scroll', () => {
    updateScrollProgress();
});

if (backToTopEl) {
    backToTopEl.addEventListener("click", () => {
        window.scrollTo({ top: 0, behavior: "smooth" });
    });
}

// Initialize scroll progress check
if (window.location.hash && document.querySelector(window.location.hash)) {
    window.switchPanel(window.location.hash);
} else {
    window.switchPanel('#section-home');
}
updateScrollProgress();

// ====== Scroll Reveal Animations ======
const revealObserver = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
        if (entry.isIntersecting) {
            entry.target.classList.add('revealed');
            revealObserver.unobserve(entry.target);
        }
    });
}, {
    threshold: 0.15,
    rootMargin: '0px 0px -40px 0px'
});

document.querySelectorAll('.reveal').forEach(el => {
    revealObserver.observe(el);
});

// ====== Student Profile Modal ======
let modalGpaChart = null;
let modalAttChart = null;
let modalRadarChart = null;
let modalEngChart = null;

function openStudentModal(studentId) {
    const modal = document.getElementById('studentModal');
    modal.classList.add('active');
    document.body.style.overflow = 'hidden';

    // Reset content
    document.getElementById('modalName').textContent = 'Loading...';
    document.getElementById('modalAiText').textContent = 'Generating AI recommendation...';

    apiFetch(`/student_profile/${studentId}`)
        .then(res => {
            if (!res.ok) throw new Error('Server returned ' + res.status);
            return res.json();
        })
        .then(data => {
            if (data.error) {
                document.getElementById('modalName').textContent = 'Error: ' + data.error;
                return;
            }

            const s = data.student;
            const isLight = document.body.classList.contains('light-mode');
            const gridColor = isLight ? 'rgba(0,0,0,0.08)' : 'rgba(255,255,255,0.06)';
            const textColor = isLight ? '#CBD5E1' : '#94a3b8';

            // Header
            const firstName = s.name.split(' ')[0].toLowerCase();
            const initial = s.name.charAt(0).toUpperCase();
            const avatarDiv = document.getElementById('modalAvatar');
            
            // Clear current content
            avatarDiv.innerHTML = '';
            
            const img = new Image();
            img.style.width = '100%';
            img.style.height = '100%';
            img.style.objectFit = 'cover';
            img.style.borderRadius = '50%';
            img.onload = () => {
                avatarDiv.appendChild(img);
            };
            img.onerror = () => {
                if (img.src.includes(`${studentId}.jpeg`)) {
                    img.src = `/static/images/${firstName}.jpeg`;
                } else {
                    avatarDiv.textContent = initial;
                }
            };
            img.src = `/static/images/${studentId}.jpeg`;
            
            document.getElementById('modalName').textContent = s.name;
            document.getElementById('modalDept').innerHTML = `<i data-lucide="building-2"></i> ${s.department}`;
            document.getElementById('modalYear').innerHTML = `<i data-lucide="calendar"></i> Year 2`;
            document.getElementById('modalRegNo').innerHTML = `<i data-lucide="hash"></i> ${studentId}`;

            // Destroy old charts
            if (modalGpaChart) modalGpaChart.destroy();
            if (modalAttChart) modalAttChart.destroy();
            if (modalRadarChart) modalRadarChart.destroy();
            if (modalEngChart) modalEngChart.destroy();

            // GPA Trend Chart
            modalGpaChart = new Chart(document.getElementById('modalGpaChart'), {
                type: 'line',
                data: {
                    labels: data.semesters,
                    datasets: [{
                        label: 'GPA',
                        data: data.gpas,
                        borderColor: '#00d4aa',
                        backgroundColor: 'rgba(0, 212, 170, 0.1)',
                        fill: true,
                        tension: 0.4,
                        pointBackgroundColor: '#00d4aa',
                        pointRadius: 4,
                        pointHoverRadius: 7
                    }]
                },
                options: {
                    responsive: true,
                    animation: { duration: 800, easing: 'easeOutQuart' },
                    plugins: { legend: { display: false } },
                    scales: {
                        y: { min: 0, max: 10, grid: { color: gridColor }, ticks: { color: textColor, font: { size: 11 } } },
                        x: { grid: { display: false }, ticks: { color: textColor, font: { size: 11 } } }
                    }
                }
            });

            // Grade Distribution Donut Chart
            const gradeDist = data.grade_distribution || {};
            const gradeLabels = ['O', 'A+', 'A', 'B+', 'B', 'C', 'U'];
            const gradeColors = ['#00e676', '#4caf50', '#66bb6a', '#ffeb3b', '#ff9800', '#ff5722', '#f44336'];
            const gradeData = gradeLabels.map(g => gradeDist[g] || 0);

            if (window.lucide) lucide.createIcons();
            modalAttChart = new Chart(document.getElementById('modalAttChart'), {
                type: 'doughnut',
                data: {
                    labels: gradeLabels,
                    datasets: [{
                        data: gradeData,
                        backgroundColor: gradeColors,
                        borderColor: 'transparent',
                        hoverOffset: 6
                    }]
                },
                options: {
                    responsive: true,
                    cutout: '60%',
                    animation: { duration: 800, easing: 'easeOutQuart' },
                    plugins: {
                        legend: {
                            position: 'bottom',
                            labels: { color: textColor, padding: 8, usePointStyle: true, font: { size: 10 } }
                        }
                    }
                }
            });

            // Radar Chart for Subject Performance
            modalRadarChart = new Chart(document.getElementById('modalRadarChart'), {
                type: 'radar',
                data: {
                    labels: data.radar_subjects,
                    datasets: [{
                        label: 'Marks',
                        data: data.radar_marks,
                        backgroundColor: 'rgba(0, 212, 170, 0.15)',
                        borderColor: '#00d4aa',
                        pointBackgroundColor: '#00d4aa',
                        pointRadius: 3,
                        borderWidth: 2
                    }]
                },
                options: {
                    responsive: true,
                    animation: { duration: 800, easing: 'easeOutQuart' },
                    plugins: { legend: { display: false } },
                    scales: {
                        r: {
                            beginAtZero: true,
                            max: 100,
                            grid: { color: gridColor },
                            angleLines: { color: gridColor },
                            pointLabels: { color: textColor, font: { size: 10 } },
                            ticks: { color: textColor, backdropColor: 'transparent', font: { size: 9 } }
                        }
                    }
                }
            });

            // Credit Points per Semester Chart
            const creditData = data.credit_sums || data.semester_avgs || [];
            modalEngChart = new Chart(document.getElementById('modalEngChart'), {
                type: 'bar',
                data: {
                    labels: data.semesters,
                    datasets: [{
                        label: 'Credit Points',
                        data: creditData,
                        backgroundColor: creditData.map((v, i) => {
                            const colors = ['rgba(0, 212, 170, 0.6)', 'rgba(99, 102, 241, 0.6)', 'rgba(167, 139, 250, 0.6)'];
                            return colors[i % colors.length];
                        }),
                        borderRadius: 6
                    }]
                },
                options: {
                    responsive: true,
                    animation: { duration: 800, easing: 'easeOutQuart' },
                    plugins: { legend: { display: false } },
                    scales: {
                        y: { beginAtZero: true, grid: { color: gridColor }, ticks: { color: textColor, font: { size: 11 } } },
                        x: { grid: { display: false }, ticks: { color: textColor, font: { size: 11 } } }
                    }
                }
            });

            // AI Recommendation
            document.getElementById('modalAiText').textContent = data.recommendation;

            // Fetch and render heatmap
            renderHeatmap(studentId);
        })
        .catch(err => {
            console.error('Student profile error:', err);
            document.getElementById('modalName').textContent = 'Failed to load profile';
            document.getElementById('modalAiText').textContent = err.message;
        });
}

// ====== Heatmap Renderer ======
function renderHeatmap(studentId) {
    const container = document.getElementById('heatmapContent');
    container.innerHTML = '<em style="color: var(--text-muted);">Loading heatmap...</em>';

    apiFetch(`/student_heatmap/${studentId}`)
        .then(res => {
            if (!res.ok) throw new Error('Server returned ' + res.status);
            return res.json();
        })
        .then(data => {
            if (data.error || !data.heatmap) {
                container.innerHTML = '<em style="color: var(--text-muted);">Heatmap data unavailable.</em>';
                return;
            }

            let html = '';
            const semesters = Object.keys(data.heatmap);

            if (semesters.length === 0) {
                container.innerHTML = '<em style="color: var(--text-muted);">No marks data available.</em>';
                return;
            }

            semesters.forEach(sem => {
                html += `<div class="heatmap-semester">`;
                html += `<div class="heatmap-semester-label">${sem}</div>`;
                html += `<div class="heatmap-grid">`;

                data.heatmap[sem].forEach(sub => {
                    let colorClass = 'hm-safe';
                    if (sub.total < 50) colorClass = 'hm-danger';
                    else if (sub.total < 70) colorClass = 'hm-warning';

                    html += `
                        <div class="heatmap-cell ${colorClass}" title="${escapeHtml(sub.subject)}: ${escapeHtml(sub.grade || 'N/A')} (Marks: ${sub.total}, Internal: ${sub.internal}, External: ${sub.external})">
                            <span class="hm-mark">${escapeHtml(sub.grade || 'N/A')}</span>
                            <span class="hm-subject">${escapeHtml(sub.subject)}</span>
                        </div>
                    `;
                });

                html += `</div></div>`;
            });

            container.innerHTML = html;
        })
        .catch(err => {
            console.error('Heatmap error:', err);
            container.innerHTML = '<em style="color: var(--text-muted);">Failed to load heatmap.</em>';
        });
}

// Close modal
document.getElementById('modalClose').addEventListener('click', () => {
    document.getElementById('studentModal').classList.remove('active');
    document.body.style.overflow = '';
});

document.getElementById('studentModal').addEventListener('click', (e) => {
    if (e.target === e.currentTarget) {
        document.getElementById('studentModal').classList.remove('active');
        document.body.style.overflow = '';
    }
});

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        document.getElementById('studentModal').classList.remove('active');
        document.body.style.overflow = '';
    }
});

// ====== Dark/Light Mode Toggle ======
// Load saved preference (handled by first declaration above)

// ====== Upload Form Handler ======
(function() {
    const dropZone = document.getElementById('dropZone');
    const fileInput = document.getElementById('excelFile');
    const fileSelected = document.getElementById('fileSelected');
    const fileName = document.getElementById('fileName');
    const removeFile = document.getElementById('removeFile');
    const sheetPreview = document.getElementById('sheetPreview');
    const sheetList = document.getElementById('sheetList');
    const uploadForm = document.getElementById('uploadForm');
    const uploadStatus = document.getElementById('uploadStatus');
    const statusContent = document.getElementById('statusContent');
    const uploadBtn = document.getElementById('uploadBtn');

    if (!dropZone) return;

    // File drop handling
    dropZone.addEventListener('dragover', (e) => {
        e.preventDefault();
        dropZone.classList.add('drag-over');
    });

    dropZone.addEventListener('dragleave', () => {
        dropZone.classList.remove('drag-over');
    });

    dropZone.addEventListener('drop', (e) => {
        e.preventDefault();
        dropZone.classList.remove('drag-over');
        const files = e.dataTransfer.files;
        if (files.length > 0) {
            fileInput.files = files;
            handleFileSelect(files[0]);
        }
    });

    fileInput.addEventListener('change', (e) => {
        if (e.target.files.length > 0) {
            handleFileSelect(e.target.files[0]);
        }
    });

    removeFile.addEventListener('click', () => {
        fileInput.value = '';
        dropZone.style.display = 'flex';
        fileSelected.style.display = 'none';
        sheetPreview.style.display = 'none';
    });

    function handleFileSelect(file) {
        const validTypes = [
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'application/vnd.ms-excel',
            'text/csv'
        ];
        const extension = file.name.split('.').pop().toLowerCase();

        if (!validTypes.includes(file.type) && !['xlsx', 'xls', 'csv'].includes(extension)) {
            showToast('Please upload a valid Excel or CSV file', 'error');
            return;
        }

        dropZone.style.display = 'none';
        fileSelected.style.display = 'flex';
        fileName.textContent = file.name;
        if (window.lucide) window.lucide.createIcons();

        // Show sheet preview for Excel files
        if (extension === 'xlsx' || extension === 'xls') {
            sheetPreview.style.display = 'block';
            sheetList.innerHTML = '<p class="loading">Reading sheets...</p>';
            if (window.lucide) window.lucide.createIcons();

            const formData = new FormData();
            formData.append('file', file);

            fetch('/get_sheet_names', {
                method: 'POST',
                body: formData
            })
            .then(res => res.json())
            .then(data => {
                if (data.sheets) {
                    sheetList.innerHTML = data.sheets.map(sheet => `
                        <div class="sheet-item">
                            <i data-lucide="file-spreadsheet"></i>
                            <span>${sheet}</span>
                        </div>
                    `).join('');
                    if (window.lucide) window.lucide.createIcons();
                }
            })
            .catch(err => {
                sheetList.innerHTML = '<p class="error">Could not read sheets</p>';
            });
        } else {
            sheetList.innerHTML = `
                <div class="sheet-item">
                    <i data-lucide="file-text"></i>
                    <span>CSV File (single sheet)</span>
                </div>
            `;
            if (window.lucide) window.lucide.createIcons();
        }
    }

    uploadForm.addEventListener('submit', async (e) => {
        e.preventDefault();

        const className = document.getElementById('className').value.trim();
        const file = fileInput.files[0];

        if (!className || !file) {
            showToast('Please fill in all fields', 'error');
            return;
        }

        uploadBtn.disabled = true;
        uploadBtn.innerHTML = '<i data-lucide="loader"></i> Processing...';
        if (window.lucide) window.lucide.createIcons();

        const formData = new FormData();
        formData.append('className', className);
        formData.append('file', file);

        uploadStatus.style.display = 'block';
        statusContent.innerHTML = '<p class="loading">Creating database and tables...</p>';
        if (window.lucide) window.lucide.createIcons();

        try {
            const response = await fetch('/upload_excel', {
                method: 'POST',
                body: formData
            });

            const data = await response.json();

            if (response.ok) {
                statusContent.innerHTML = `
                    <div class="status-success">
                        <i data-lucide="check-circle"></i>
                        <div>
                            <strong>Success!</strong>
                            <p>Database <code>${data.db_name}</code> created with ${data.tables_created} tables</p>
                            <p>${data.rows_inserted} rows inserted</p>
                        </div>
                    </div>
                `;
                showToast('Upload completed successfully!', 'success');
            } else {
                statusContent.innerHTML = `
                    <div class="status-error">
                        <i data-lucide="x-circle"></i>
                        <div>
                            <strong>Error</strong>
                            <p>${data.error || 'Upload failed'}</p>
                        </div>
                    </div>
                `;
                showToast(data.error || 'Upload failed', 'error');
            }
        } catch (err) {
            statusContent.innerHTML = `
                <div class="status-error">
                    <i data-lucide="x-circle"></i>
                    <div>
                        <strong>Error</strong>
                        <p>${err.message}</p>
                    </div>
                </div>
            `;
            showToast('Upload failed: ' + err.message, 'error');
        }

        uploadBtn.disabled = false;
        uploadBtn.innerHTML = '<i data-lucide="database"></i> Create Database & Populate';
        if (window.lucide) window.lucide.createIcons();
    });
})();

