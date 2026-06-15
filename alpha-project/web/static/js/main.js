/**
 * WorldQuant Brain Alpha 搜索引擎 — 前端 JS
 * 通用工具函数、图表初始化、全局 UI 组件
 */

// API 基地址（同源，Flask 处理所有 /api/* 路由）
const API_BASE = '';

/**
 * 统一 API 请求函数
 */
function apiFetch(path, options) {
    return fetch(API_BASE + path, options);
}

// Chart.js 全局配置
Chart.defaults.font.family = '"Microsoft YaHei", "Segoe UI", sans-serif';
Chart.defaults.font.size = 12;
Chart.defaults.plugins.legend.labels.usePointStyle = true;

/**
 * 通用 fetch 封装，自动处理错误
 */
async function fetchJSON(url) {
    try {
        const resp = await fetch(url);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return await resp.json();
    } catch (err) {
        console.error(`Fetch failed: ${url}`, err);
        return null;
    }
}

// ═══════════════════════════════════════════════════════════
// 全局 UI 组件
// ═══════════════════════════════════════════════════════════

/**
 * Toast 通知（右上角弹出，3 秒自动消失）
 */
function showToast(message, type = 'info') {
    let container = document.getElementById('toast-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'toast-container';
        container.style.cssText = 'position:fixed;top:80px;right:20px;z-index:9999;max-width:380px;';
        document.body.appendChild(container);
    }
    const colors = {
        success: 'bg-success',
        danger: 'bg-danger',
        warning: 'bg-warning text-dark',
        info: 'bg-info text-dark',
    };
    const icons = {
        success: 'bi-check-circle',
        danger: 'bi-x-circle',
        warning: 'bi-exclamation-triangle',
        info: 'bi-info-circle',
    };
    const toast = document.createElement('div');
    toast.className = `toast show align-items-center ${colors[type] || colors.info} border-0 mb-2`;
    toast.setAttribute('role', 'alert');
    toast.innerHTML = `
        <div class="d-flex">
            <div class="toast-body"><i class="bi ${icons[type] || icons.info} me-2"></i>${message}</div>
            <button type="button" class="btn-close btn-close-white me-2 m-auto" onclick="this.closest('.toast').remove()"></button>
        </div>`;
    container.appendChild(toast);
    setTimeout(() => { toast.classList.remove('show'); setTimeout(() => toast.remove(), 300); }, 3000);
}

/**
 * 带加载态的 API 请求
 * @param {string} containerId - 容器元素 ID
 * @param {string} url - API 地址
 * @param {function} callback - 成功回调 (data) => void
 * @param {object} fetchOptions - fetch 选项（POST 等）
 */
async function fetchWithLoading(containerId, url, callback, fetchOptions = null) {
    const container = document.getElementById(containerId);
    if (!container) return;

    // 显示加载态
    const originalHTML = container.innerHTML;
    container.innerHTML = `
        <div class="text-center py-5">
            <div class="spinner-border text-primary" role="status">
                <span class="visually-hidden">加载中...</span>
            </div>
            <p class="text-muted mt-2">加载数据中...</p>
        </div>`;

    try {
        const resp = fetchOptions ? await fetch(url, fetchOptions) : await fetch(url);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}: ${resp.statusText}`);
        const data = await resp.json();
        container.innerHTML = '';  // 清空加载态
        callback(data);
    } catch (err) {
        container.innerHTML = `
            <div class="alert alert-danger d-flex align-items-center" role="alert">
                <i class="bi bi-exclamation-triangle-fill me-2"></i>
                <div>
                    <strong>加载失败</strong> — ${err.message}
                    <br><small class="text-muted">请检查 Flask 服务是否运行在端口 5000</small>
                </div>
            </div>`;
        showToast(`数据加载失败: ${err.message}`, 'danger');
    }
}

/**
 * 创建带加载态的图表
 */
async function fetchChart(canvasId, url, chartConfigFn) {
    const canvas = document.getElementById(canvasId);
    if (!canvas) return;
    const wrapper = canvas.parentElement;

    // 显示 spinner
    const spinner = document.createElement('div');
    spinner.className = 'text-center py-4 chart-spinner';
    spinner.innerHTML = '<div class="spinner-border spinner-border-sm text-secondary"></div>';
    wrapper.appendChild(spinner);
    canvas.style.opacity = '0.3';

    try {
        const resp = await fetch(url);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        spinner.remove();
        canvas.style.opacity = '1';
        chartConfigFn(data);
    } catch (err) {
        spinner.remove();
        canvas.style.opacity = '1';
        wrapper.innerHTML = `<div class="text-center py-4 text-danger small"><i class="bi bi-exclamation-circle"></i> 图表加载失败: ${err.message}</div>`;
    }
}

// ═══════════════════════════════════════════════════════════
// 颜色方案
// ═══════════════════════════════════════════════════════════
const PALETTE = {
    primary: 'rgba(13, 110, 253, 0.7)',
    success: 'rgba(25, 135, 84, 0.7)',
    warning: 'rgba(255, 193, 7, 0.7)',
    danger:  'rgba(220, 53, 69, 0.7)',
    info:    'rgba(13, 202, 240, 0.7)',
    purple:  'rgba(111, 66, 193, 0.7)',
    pink:    'rgba(214, 51, 132, 0.7)',
    teal:    'rgba(32, 201, 151, 0.7)',
    orange:  'rgba(253, 126, 20, 0.7)',
    grey:    'rgba(108, 117, 125, 0.7)',
};

const CHART_COLORS = Object.values(PALETTE);

// ═══════════════════════════════════════════════════════════
// 图表工厂
// ═══════════════════════════════════════════════════════════

/**
 * 创建环形图
 */
function createDoughnutChart(canvasId, labels, data) {
    const ctx = document.getElementById(canvasId);
    if (!ctx) return null;
    return new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: labels,
            datasets: [{
                data: data,
                backgroundColor: CHART_COLORS.slice(0, labels.length),
                borderWidth: 2,
                borderColor: '#fff'
            }]
        },
        options: {
            responsive: true,
            plugins: {
                legend: { position: 'bottom' }
            }
        }
    });
}

/**
 * 创建柱状图
 */
function createBarChart(canvasId, labels, data, options = {}) {
    const ctx = document.getElementById(canvasId);
    if (!ctx) return null;
    return new Chart(ctx, {
        type: 'bar',
        data: {
            labels: labels,
            datasets: [{
                label: options.label || '数量',
                data: data,
                backgroundColor: options.color || PALETTE.primary,
                borderColor: options.borderColor || 'rgba(13, 110, 253, 1)',
                borderWidth: 1
            }]
        },
        options: {
            responsive: true,
            indexAxis: options.horizontal ? 'y' : 'x',
            plugins: {
                legend: { display: options.showLegend || false }
            },
            scales: {
                x: { beginAtZero: true },
                y: { beginAtZero: true }
            }
        }
    });
}

// ═══════════════════════════════════════════════════════════
// 表格搜索过滤（客户端）
// ═══════════════════════════════════════════════════════════
function filterTable(inputId, tableId) {
    const input = document.getElementById(inputId);
    const table = document.getElementById(tableId);
    if (!input || !table) return;
    input.addEventListener('input', function() {
        const keyword = this.value.toLowerCase();
        const rows = table.querySelectorAll('tbody tr');
        rows.forEach(row => {
            const text = row.textContent.toLowerCase();
            row.style.display = text.includes(keyword) ? '' : 'none';
        });
    });
}

// ═══════════════════════════════════════════════════════════
// CSV 导出
// ═══════════════════════════════════════════════════════════
function downloadCSV(url, filename) {
    const a = document.createElement('a');
    a.href = url;
    a.download = filename || 'export.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    showToast('导出成功', 'success');
}

// ═══════════════════════════════════════════════════════════
// 暗色主题切换
// ═══════════════════════════════════════════════════════════
function toggleTheme() {
    const body = document.body;
    const isDark = body.classList.toggle('dark-theme');
    localStorage.setItem('theme', isDark ? 'dark' : 'light');
    const icon = document.getElementById('themeIcon');
    if (icon) icon.className = isDark ? 'bi bi-sun' : 'bi bi-moon';
}

// 页面加载时恢复主题
(function() {
    if (localStorage.getItem('theme') === 'dark') {
        document.body.classList.add('dark-theme');
    }
})();

// ═══════════════════════════════════════════════════════════
// 初始化
// ═══════════════════════════════════════════════════════════
document.addEventListener('DOMContentLoaded', function() {
    // 初始化所有 tooltip
    var tooltipTriggerList = [].slice.call(document.querySelectorAll('[data-bs-toggle="tooltip"]'));
    tooltipTriggerList.map(function(el) {
        return new bootstrap.Tooltip(el);
    });
    // 恢复主题图标
    const icon = document.getElementById('themeIcon');
    if (icon) icon.className = document.body.classList.contains('dark-theme') ? 'bi bi-sun' : 'bi bi-moon';
});

// ═══════════════════════════════════════════════════════════
// 金融图表工具函数
// ═══════════════════════════════════════════════════════════

const FINANCIAL_COLORS = {
    profit: 'rgba(25, 135, 84, 0.8)',
    loss: 'rgba(220, 53, 69, 0.8)',
    neutral: 'rgba(255, 193, 7, 0.8)',
    primary: 'rgba(13, 110, 253, 0.8)',
    secondary: 'rgba(108, 117, 125, 0.8)',
};

/**
 * 根据 Sharpe 值返回对应颜色
 */
function sharpeColor(value, alpha = 0.8) {
    if (value >= 1.0) return `rgba(25, 135, 84, ${alpha})`;
    if (value >= 0.85) return `rgba(13, 110, 253, ${alpha})`;
    if (value >= 0.5) return `rgba(255, 193, 7, ${alpha})`;
    if (value >= 0) return `rgba(108, 117, 125, ${alpha})`;
    return `rgba(220, 53, 69, ${alpha})`;
}

/**
 * 创建带标注线的柱状图
 */
function createBarChartWithThreshold(canvasId, labels, data, threshold, options = {}) {
    const ctx = document.getElementById(canvasId);
    if (!ctx) return null;

    const colors = data.map(v => sharpeColor(v));
    return new Chart(ctx, {
        type: 'bar',
        data: {
            labels: labels,
            datasets: [{
                label: options.label || 'Sharpe',
                data: data,
                backgroundColor: colors.map(c => c.replace(')', ', 0.6)').replace('rgba', 'rgba')),
                borderColor: colors,
                borderWidth: 1,
            }]
        },
        options: {
            responsive: true,
            plugins: {
                legend: { display: false },
                annotation: threshold ? {
                    annotations: {
                        thresholdLine: {
                            type: 'line',
                            yMin: threshold, yMax: threshold,
                            borderColor: 'rgba(25, 135, 84, 0.8)',
                            borderWidth: 2, borderDash: [6, 3],
                            label: {
                                display: true,
                                content: `阈值: ${threshold}`,
                                position: 'end',
                            }
                        }
                    }
                } : {},
            },
            scales: {
                x: { title: { display: true, text: options.xLabel || '' } },
                y: { title: { display: true, text: options.yLabel || '' }, beginAtZero: true },
            }
        }
    });
}
