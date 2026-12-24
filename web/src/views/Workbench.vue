<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import RegionSelect from '../components/RegionSelect.vue'
import { tf, regionLabel } from '../i18n'
import { ensureLive, loadBalance, useLive, clearLogs } from '../live'

type Region = { code: string; zh: string; en: string }

const form = ref({ count: 1, threads: 1, delay: 5, domain: 'icloud.com', auto_enqueue: true })
const addPhone = ref(false)
const customMails = ref(localStorage.getItem('harbor_custom_mails') || '')
const aliasEnabled = ref(localStorage.getItem('harbor_alias_enabled') === '1')
const customAvailStats = ref<{ orig: number; alias: number; total: number } | null>(null)
const customCleanInfo = ref('')
const customCleaning = ref(false)
let customCleanTimer: number | undefined
let customLivePollTimer: number | undefined
const { stat, items, logs, balance } = useLive()
const err = ref('')
const region = ref('RAND')
const regions = ref<Region[]>([])
const regionBusy = ref(false)

const cfgTab = ref<'all' | 'basic' | 'advanced'>('all')
const itemFilter = ref<'all' | 'running' | 'success' | 'failed'>('all')
const logCopied = ref(false)
let logCopyTimer: number | undefined

const isCustomDomain = computed(() => form.value.domain === 'custom')
const parsedCustomCount = computed(() => {
  const seen = new Set<string>()
  for (const rawLine of customMails.value.split('\n')) {
    const s = rawLine.trim()
    if (!s || s.startsWith('#')) continue
    let email = ''
    let url = ''
    if (s.includes('----')) {
      const idx = s.indexOf('----')
      email = s.slice(0, idx).trim()
      url = s.slice(idx + 4).trim()
    } else if (s.includes('|')) {
      const idx = s.indexOf('|')
      email = s.slice(0, idx).trim()
      url = s.slice(idx + 1).trim()
    } else if (/^https?:\/\//i.test(s)) {
      url = s
      const m = s.match(/[?&](?:e|email)=([^&]+)/i)
      if (m) email = decodeURIComponent(m[1]).split(':')[0].trim()
    } else {
      const parts = s.replace(/,/g, ' ').split(/\s+/).filter(Boolean)
      if (parts.length >= 2) {
        email = parts[0].trim()
        url = parts[1].trim()
      }
    }
    if (email.includes('@') && /^https?:\/\//i.test(url)) {
      seen.add(email.toLowerCase())
    }
  }
  return seen.size
})

async function cleanCustomMails(manual = false) {
  const raw = customMails.value
  if (!raw.trim()) {
    customCleanInfo.value = ''
    customAvailStats.value = null
    return
  }
  if (customCleaning.value) return
  customCleaning.value = true
  try {
    const r = await fetch('/api/run/custom-check', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ custom_mails: raw, alias_enabled: aliasEnabled.value }),
    })
    if (!r.ok) return
    const j = await r.json()
    const dup = Number(j.dup_removed || 0)
    const exist = Number(j.existing_removed || 0)
    const inv = Number(j.invalid_removed || 0)
    const rem = Number(j.remaining || 0)
    const orig = Number(j.orig_available ?? rem)
    const alias = Number(j.alias_available ?? 0)
    customAvailStats.value = { orig, alias, total: rem }
    if (dup > 0 || exist > 0 || inv > 0 || (typeof j.cleaned_text === 'string' && j.cleaned_text !== raw.trim())) {
      if (customMails.value === raw && typeof j.cleaned_text === 'string') {
        customMails.value = j.cleaned_text
        try {
          localStorage.setItem('harbor_custom_mails', j.cleaned_text)
        } catch {
          /* 忽略 */
        }
      }
    }
    const notes: string[] = []
    if (dup > 0) notes.push(`去重 ${dup}`)
    if (exist > 0) notes.push(`移除在库 ${exist}`)
    if (inv > 0) notes.push(`忽略无效 ${inv}`)
    if (notes.length) {
      customCleanInfo.value = '已自动' + notes.join(' · ')
    } else if (manual) {
      customCleanInfo.value = '无重复或在库账号'
    }
    if (rem > 0 && !stat.value.running && form.value.count > rem) {
      form.value.count = rem
    }
  } catch {
    /* 忽略 */
  } finally {
    customCleaning.value = false
  }
}

function clearCustomMails() {
  customMails.value = ''
  customCleanInfo.value = ''
  customAvailStats.value = null
}

function scheduleCustomClean() {
  if (customCleanTimer) window.clearTimeout(customCleanTimer)
  customCleanTimer = window.setTimeout(() => {
    if (isCustomDomain.value) void cleanCustomMails(false)
  }, 450)
}

watch(customMails, (val) => {
  try {
    localStorage.setItem('harbor_custom_mails', val)
  } catch {
    /* 忽略 */
  }
  if (isCustomDomain.value) {
    scheduleCustomClean()
  }
})

watch(aliasEnabled, (val) => {
  try {
    localStorage.setItem('harbor_alias_enabled', val ? '1' : '0')
  } catch {
    /* 忽略 */
  }
  if (isCustomDomain.value && customMails.value.trim()) {
    void cleanCustomMails(false)
  } else {
    customAvailStats.value = null
  }
})

watch(
  () => form.value.domain,
  (d) => {
    if (d === 'custom' && customMails.value.trim()) {
      void cleanCustomMails(false)
    }
  },
)

watch(
  () => [stat.value.ok, stat.value.running] as const,
  ([ok, running], [prevOk, prevRunning]) => {
    if (!isCustomDomain.value || !customMails.value.trim()) return
    if (ok > (prevOk || 0) || (prevRunning && !running)) {
      void cleanCustomMails(false)
    }
  },
)

const canStart = computed(() => !stat.value.running)
const statusText = computed(() => (stat.value.running ? '运行中' : '空闲'))
const progressPct = computed(() => {
  const total = Number(stat.value.total) || 0
  if (total <= 0) return 0
  return Math.min(100, Math.max(0, (Number(stat.value.done) / total) * 100))
})
const rateText = computed(() => `${(Number(stat.value.rate) || 0).toFixed(1)}%`)
const regionText = computed(() => {
  const picked = regions.value.find((x) => x.code === region.value)
  return picked ? regionLabel(picked) : region.value || 'RAND'
})
const availableCount = computed(() => {
  if (customAvailStats.value) return customAvailStats.value.total
  return aliasEnabled.value ? parsedCustomCount.value * 2 : parsedCustomCount.value
})

function itemStateKey(state: string): 'success' | 'failed' | 'running' {
  if (state === 'ok') return 'success'
  if (state === 'fail') return 'failed'
  return 'running'
}

function itemStateText(state: string) {
  if (state === 'ok') return tf('work.state.ok', {})
  if (state === 'fail') return tf('work.state.fail', {})
  return tf('work.state.running', {})
}

const filteredItems = computed(() => {
  const f = itemFilter.value
  if (f === 'all') return items.value
  return items.value.filter((it) => itemStateKey(it.state) === f)
})

async function copyLogs() {
  if (!logs.value.length) return
  const text = logs.value.map((l) => `[${l.t}] ${l.m}`).join('\n')
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
    } catch {
      /* 忽略 */
    }
  }
  logCopied.value = true
  if (logCopyTimer) window.clearTimeout(logCopyTimer)
  logCopyTimer = window.setTimeout(() => (logCopied.value = false), 1600)
}

let localLogSeq = 1000000
function addLog(t: string, m: string) {
  logs.value = [{ _id: ++localLogSeq, t, m }, ...logs.value].slice(0, 200)
}

async function refreshStat() {
  try {
    const r = await fetch('/api/run/stat', { cache: 'no-store' })
    if (r.ok) {
      const j = await r.json()
      const total = Number(j?.total || 0)
      const done = Number(j?.done || 0)
      const in_flight = Number(j?.in_flight || 0)
      const remaining = typeof j?.remaining === 'number' ? j.remaining : Math.max(0, total - done - in_flight)
      const ok = Number(j?.ok || 0)
      const pOk = Number(j?.phone_ok || 0)
      const pFail = Number(j?.phone_fail || 0)
      const pDone = pOk + pFail
      stat.value = {
        running: !!j?.running,
        mfa_running: !!j?.mfa_running,
        total,
        done,
        in_flight,
        remaining,
        ok,
        fail: Number(j?.fail || 0),
        rate: typeof j?.rate === 'number' ? j.rate : done > 0 ? (ok * 100) / done : 0,
        phone_ok: pOk,
        phone_fail: pFail,
        phone_done: pDone,
        phone_rate: typeof j?.phone_rate === 'number' ? j.phone_rate : pDone > 0 ? (pOk * 100) / pDone : 0,
      }
    }
  } catch {
    /* 忽略 */
  }
}

async function loadRegion() {
  try {
    const r = await fetch('/api/regions')
    if (r.ok) {
      const j = await r.json()
      if (Array.isArray(j.regions) && j.regions.length) regions.value = j.regions
    }
    const rs = await fetch('/api/settings')
    if (rs.ok) {
      const s = await rs.json()
      if (s.region) region.value = s.region
      addPhone.value = !!s.add_phone
    }
  } catch {
    /* 忽略 */
  }
}

// 切换地区即写回设置，代理串由后端改写
async function changeRegion(code?: string) {
  if (typeof code === 'string' && code) region.value = code
  regionBusy.value = true
  try {
    const rs = await fetch('/api/settings')
    const cur = rs.ok ? await rs.json() : {}
    await fetch('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({
        region: region.value,
        domain: cur.domain,
        default_jobs: cur.default_jobs,
        default_wait: cur.default_wait,
        add_password: cur.add_password,
        add_mfa: cur.add_mfa,
      }),
    })
    const picked = regions.value.find((x) => x.code === region.value)
    const label = picked ? regionLabel(picked) : region.value
    addLog(new Date().toTimeString().slice(0, 8), tf('work.regionChanged', { region: label }))
    await loadBalance()
  } finally {
    regionBusy.value = false
  }
}

async function toggleAddPhone() {
  try {
    await fetch('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ add_phone: addPhone.value }),
    })
    addLog(
      new Date().toTimeString().slice(0, 8),
      addPhone.value ? '已开启异步 add-phone（Q6 绑定手机号）' : '已关闭异步 add-phone',
    )
  } catch {
    /* 忽略 */
  }
}

async function start() {
  err.value = ''
  if (isCustomDomain.value && parsedCustomCount.value === 0) {
    err.value = '请先在下方输入框中导入至少一条有效邮箱（格式：邮箱----取码链接）'
    return
  }
  clearLogs()
  const payload = isCustomDomain.value
    ? { ...form.value, custom_mails: customMails.value, alias_enabled: aliasEnabled.value }
    : form.value
  const r = await fetch('/api/run/start', { method: 'POST', body: JSON.stringify(payload) })
  if (!r.ok) {
    const j = await r.json().catch(() => ({}))
    err.value = j.error ?? tf('work.startFailed', {})
    return
  }
  await refreshStat()
}

async function stop() {
  await fetch('/api/run/stop', { method: 'POST' })
}

onMounted(() => {
  ensureLive()
  loadRegion()
  if (isCustomDomain.value && customMails.value.trim()) {
    void cleanCustomMails(false)
  }
  customLivePollTimer = window.setInterval(() => {
    if (isCustomDomain.value && customMails.value.trim()) {
      void cleanCustomMails(false)
    }
  }, 2500)
})

onUnmounted(() => {
  if (customLivePollTimer) {
    window.clearInterval(customLivePollTimer)
    customLivePollTimer = undefined
  }
  if (logCopyTimer) {
    window.clearTimeout(logCopyTimer)
    logCopyTimer = undefined
  }
})
</script>

<template>
  <div class="page-head">
    <div>
      <div class="page-title-row">
        <h1 class="page-title">{{ tf('work.title', {}) }}</h1>
        <span class="status-pill" :class="{ idle: !stat.running }">
          <span class="dot" :class="{ 'dot-on': stat.running }"></span>{{ statusText }}
        </span>
      </div>
      <p class="page-desc">{{ tf('work.sub', {}) }}</p>
    </div>
    <div class="head-actions">
      <button class="btn-plain" :disabled="canStart" @click="stop">{{ tf('work.stop', {}) }}</button>
      <button class="btn-primary" :disabled="!canStart" @click="start">{{ tf('work.start', {}) }}</button>
    </div>
  </div>

  <p v-if="err" class="hint" style="color: var(--danger)">{{ err }}</p>

  <div class="run-banner">
    <div class="run-banner-left">
      <svg class="run-banner-icon" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="10" cy="10" r="7.25" /><path d="M10 6.5v4.25M10 13.75h.01" /></svg>
      <div v-if="stat.running" class="run-banner-text">
        <strong>当前任务正在执行</strong>
        · 出口地区 {{ regionText }}
        · 本批 {{ stat.total }} 个，已完成 {{ stat.done }} 个
      </div>
      <div v-else class="run-banner-text">
        <strong>当前没有运行中的任务</strong>
        · 配置参数后点击「{{ tf('work.start', {}) }}」
      </div>
    </div>
    <div class="run-banner-right">
      <span>{{ tf('work.balance', {}) }} <b>{{ balance }}</b></span>
      <span class="run-banner-sep"></span>
      <span>异步队列 <b>{{ stat.mfa_running ? '运行中' : '待命' }}</b></span>
    </div>
  </div>

  <section class="metrics" aria-label="任务关键指标">
    <div class="metric">
      <div class="metric-label">当前状态</div>
      <div class="metric-value running">
        <span class="dot" :class="{ 'dot-on': stat.running }"></span>
        <span>{{ statusText }}</span>
      </div>
      <div class="metric-sub">异步任务 {{ stat.mfa_running ? '运行中' : '待命' }}</div>
    </div>
    <div class="metric">
      <div class="metric-label">本批进度</div>
      <div class="metric-value">
        <span>{{ stat.done }}</span>
        <span class="unit">/ {{ stat.total }}</span>
      </div>
      <div class="progress-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="Math.round(progressPct)">
        <div class="progress-fill" :style="{ width: progressPct + '%' }"></div>
      </div>
    </div>
    <div class="metric">
      <div class="metric-label">成功 / 失败</div>
      <div class="metric-value split-num">
        <span class="ok">{{ stat.ok }}</span>
        <span class="slash">/</span>
        <span class="bad">{{ stat.fail }}</span>
      </div>
      <div class="metric-sub">
        成功率 <span class="mini-tag g">{{ rateText }}</span>
        <span class="mini-tag r">接码 {{ stat.phone_ok }} / {{ stat.phone_fail }}</span>
      </div>
    </div>
    <div class="metric">
      <div class="metric-label">并发 / 剩余</div>
      <div class="metric-value">
        <span>{{ stat.in_flight }}</span>
        <span class="unit">并发 ·</span>
        <span>{{ stat.remaining }}</span>
        <span class="unit">剩余</span>
      </div>
      <div class="metric-sub">目标并发 {{ form.threads }}</div>
    </div>
  </section>

  <section class="panel config-panel" aria-labelledby="configTitle">
    <div class="panel-head">
      <h2 id="configTitle" class="panel-title">
        {{ tf('work.params', {}) }}
        <span class="panel-hint">修改后立即作用于下一次执行</span>
      </h2>
      <div class="seg" role="tablist" aria-label="参数分组">
        <button type="button" role="tab" :aria-selected="cfgTab === 'all'" @click="cfgTab = 'all'">全部</button>
        <button type="button" role="tab" :aria-selected="cfgTab === 'basic'" @click="cfgTab = 'basic'">基础参数</button>
        <button type="button" role="tab" :aria-selected="cfgTab === 'advanced'" @click="cfgTab = 'advanced'">高级设置</button>
      </div>
    </div>

    <div class="config-body">
      <div v-show="cfgTab === 'all' || cfgTab === 'basic'" class="config-section">
        <div class="config-section-head">
          <div class="config-section-title"><span class="section-index">01</span>基础参数</div>
          <span class="config-section-note">控制批量规模与网络出口</span>
        </div>
        <div class="field-grid">
          <div class="field">
            <label class="field-label" for="wbCount">{{ tf('work.count', {}) }} <span class="field-help">本批目标账号数</span></label>
            <div class="input-wrap">
              <input id="wbCount" v-model.number="form.count" type="number" min="1" />
              <span class="input-unit">个</span>
            </div>
          </div>
          <div class="field">
            <label class="field-label" for="wbThreads">{{ tf('work.threads', {}) }} <span class="field-help">1–50</span></label>
            <div class="input-wrap">
              <input id="wbThreads" v-model.number="form.threads" type="number" min="1" max="50" />
              <span class="input-unit">线程</span>
            </div>
          </div>
          <div class="field">
            <label class="field-label" for="wbDelay">{{ tf('work.delay', {}) }} <span class="field-help">每个账号之间</span></label>
            <div class="input-wrap">
              <input id="wbDelay" v-model.number="form.delay" type="number" min="0" />
              <span class="input-unit">秒</span>
            </div>
          </div>
          <div class="field">
            <label class="field-label" for="wbDomain">{{ tf('work.domain', {}) }} <span class="field-help">生成账号后缀</span></label>
            <select id="wbDomain" v-model="form.domain" class="text-input">
              <option value="icloud.com">icloud.com</option>
              <option value="gmail.com">gmail.com</option>
              <option value="outlook.com">outlook.com</option>
              <option value="custom">自定义邮箱</option>
            </select>
          </div>
          <div class="field">
            <label class="field-label">
              {{ tf('work.region', {}) }}
              <span v-if="regionBusy" class="field-help">· {{ tf('work.regionBusy', {}) }}</span>
            </label>
            <RegionSelect
              v-model="region"
              :regions="regions"
              :disabled="regionBusy || stat.running"
              @select="changeRegion"
            />
          </div>
        </div>
      </div>

      <div v-show="cfgTab === 'all' || cfgTab === 'advanced'" class="config-section">
        <div class="config-section-head">
          <div class="config-section-title"><span class="section-index">02</span>高级设置</div>
          <span class="config-section-note">邮箱导入与异步队列策略</span>
        </div>
        <div class="advanced-grid" :class="{ single: !isCustomDomain }">
          <div v-if="isCustomDomain" class="import-box">
            <label class="field-label" for="mailImport">
              自定义邮箱导入 <span class="field-help">每行一条「邮箱----取码链接」</span>
              <span class="tag" :class="{ ok: availableCount > 0 }" style="margin-left: auto">可用 {{ availableCount }} 条</span>
            </label>
            <textarea
              id="mailImport"
              v-model="customMails"
              class="import-area"
              :disabled="stat.running"
              placeholder="alex@example.com----https://example.com/m?f=html&e=alex@example.com:token"
            ></textarea>
            <div class="import-actions">
              <button type="button" class="btn-plain btn-sm" :disabled="stat.running || customCleaning" @click="cleanCustomMails(true)">
                {{ customCleaning ? '过滤中…' : '去重/过滤在库' }}
              </button>
              <button type="button" class="btn-ghost btn-sm" :disabled="stat.running" @click="clearCustomMails">清空</button>
              <span v-if="customCleanInfo" class="import-hint">{{ customCleanInfo }}</span>
              <span v-else class="import-hint">不会调用接码平台，仅本地解析</span>
            </div>
            <div class="toggle-list" style="grid-template-columns: 1fr">
              <label class="toggle-row" :class="{ disabled: stat.running }">
                <div class="toggle-copy">
                  <span class="toggle-name">邮箱裂变</span>
                  <span class="toggle-desc">自动为每个邮箱增加 1 个 +别名，同源邮箱自动串行收码</span>
                </div>
                <input v-model="aliasEnabled" type="checkbox" class="toggle-input" :disabled="stat.running" />
                <span class="switch-ui"></span>
              </label>
            </div>
          </div>

          <div class="toggle-list">
            <label class="toggle-row">
              <div class="toggle-copy">
                <span class="toggle-name">自动入队</span>
                <span class="toggle-desc">开户成功后自动进入异步 2FA 队列</span>
              </div>
              <input v-model="form.auto_enqueue" type="checkbox" class="toggle-input" />
              <span class="switch-ui"></span>
            </label>
            <label class="toggle-row" :class="{ disabled: stat.running }">
              <div class="toggle-copy">
                <span class="toggle-name">启用异步 add-phone</span>
                <span class="toggle-desc">Q5 完成后进入 Q6 取号绑手机</span>
              </div>
              <input v-model="addPhone" type="checkbox" class="toggle-input" :disabled="stat.running" @change="toggleAddPhone" />
              <span class="switch-ui"></span>
            </label>
          </div>
        </div>
        <p class="hint">{{ tf('work.hint', {}) }}</p>
      </div>
    </div>
  </section>

  <section class="exec-grid" aria-label="执行监控">
    <div class="panel term-panel">
      <div class="panel-head">
        <div class="term-title">
          <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="3" width="15" height="14" rx="2" /><path d="m6 8 2.5 2L6 12M11 12h3.5" /></svg>
          <span>{{ tf('work.logs', {}) }}</span>
          <span class="term-live">{{ stat.running ? 'LIVE' : 'IDLE' }}</span>
        </div>
        <div class="term-tools">
          <button type="button" class="term-tool" :disabled="!logs.length" @click="copyLogs">{{ logCopied ? '已复制' : '复制日志' }}</button>
        </div>
      </div>
      <div class="term-body" role="log" aria-live="polite">
        <div v-for="l in logs" :key="l._id" v-memo="[l.t, l.m]" class="log-line">
          <span class="log-time">{{ l.t }}</span>
          <span class="log-msg">{{ l.m }}</span>
        </div>
        <p v-if="!logs.length" class="term-empty">{{ tf('work.logEmpty', {}) }}</p>
      </div>
      <div class="term-foot">
        <span>stdout · harbor-worker</span>
        <span>{{ logs.length }} 行</span>
      </div>
    </div>

    <div class="panel table-panel">
      <div class="panel-head">
        <h2 class="panel-title">{{ tf('work.items', {}) }} <span class="panel-hint">共 {{ items.length }} 条</span></h2>
        <div class="seg" role="tablist" aria-label="按状态筛选">
          <button type="button" role="tab" :aria-selected="itemFilter === 'all'" @click="itemFilter = 'all'">全部</button>
          <button type="button" role="tab" :aria-selected="itemFilter === 'running'" @click="itemFilter = 'running'">运行中</button>
          <button type="button" role="tab" :aria-selected="itemFilter === 'success'" @click="itemFilter = 'success'">成功</button>
          <button type="button" role="tab" :aria-selected="itemFilter === 'failed'" @click="itemFilter = 'failed'">失败</button>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th style="width: 38%">账号 / 邮箱</th>
              <th style="width: 24%">出口 IP</th>
              <th style="width: 22%">阶段</th>
              <th style="width: 16%">状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(it, idx) in filteredItems" :key="it.email || ('row-' + idx)" v-memo="[it.stage, it.state, it.note, it.ip]">
              <td>
                <span class="account-mail" :title="it.email || ''">{{ it.email || '—' }}</span>
              </td>
              <td>
                <span class="ip-cell">{{ it.ip || '—' }}</span>
              </td>
              <td>
                <span class="phase" :title="it.note ? `${it.stage} · ${it.note}` : it.stage">
                  {{ it.stage || '—' }}<span v-if="it.note"> · {{ it.note }}</span>
                </span>
              </td>
              <td>
                <span class="badge" :class="itemStateKey(it.state)">
                  <span class="dot"></span>{{ itemStateText(it.state) }}
                </span>
              </td>
            </tr>
            <tr v-if="!filteredItems.length">
              <td colspan="4" class="empty">{{ tf('work.itemsEmpty', {}) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </section>
</template>
