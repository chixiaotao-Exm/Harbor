<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { lang, tf, toggleLang } from './i18n'

const route = useRoute()
const sidebarOpen = ref(false)

const counts = ref({ mfa: 0, plain: 0, no_phone: 0, normal: 0 })
const ready = ref(false)
const authUser = ref<{ enabled: boolean; username: string; trust_level: number }>({
  enabled: false,
  username: '',
  trust_level: 0,
})

const pageMeta: Record<string, { group: string; title: string }> = {
  '/': { group: '运行', title: '工作台' },
  '/async': { group: '运行', title: '异步任务' },
  '/accounts': { group: '数据', title: '账号管理' },
  '/phone': { group: '数据', title: '接码' },
  '/phone-stats': { group: '数据', title: '接码国家计数' },
  '/promo-stats': { group: '数据', title: '优惠国家计数' },
  '/session-watch': { group: '自动化', title: '定时会话巡检' },
  '/price-watch': { group: '自动化', title: '自动查优惠价' },
  '/oauth': { group: '自动化', title: 'OAuth 登录' },
  '/settings': { group: '系统', title: '系统设置' },
}

const crumb = computed(() => pageMeta[route.path] || { group: '运行', title: String(route.meta.title || '') })
const avatarChar = computed(() => (authUser.value.username || '恶').slice(0, 1).toUpperCase())
const userLabel = computed(() => (authUser.value.enabled && authUser.value.username ? authUser.value.username : '恶小梦'))

watch(
  () => route.path,
  () => {
    sidebarOpen.value = false
  },
)

async function loadAuthMe() {
  try {
    const r = await fetch('/auth/me', { cache: 'no-store' })
    if (r.status === 401) {
      window.location.href = '/'
      return
    }
    if (r.ok) {
      const j = await r.json().catch(() => null)
      if (j && j.enabled && j.authenticated) {
        authUser.value = { enabled: true, username: j.username || '', trust_level: j.trust_level || 0 }
      }
    }
  } catch {
    /* ignore */
  }
}

function logout() {
  window.location.href = '/auth/logout'
}

const verInfo = ref({
  current_version: '',
  current_commit: '',
  latest_display: '',
  latest_commit: '',
  commit_msg: '',
  release_url: '',
  has_update: false,
  source_update: false,
})
const restartRequired = ref(false)
const verChecking = ref(false)
const verUpdating = ref(false)
const verNote = ref('')

let statsTimer: number | null = null
let verTimer: number | null = null
let noteTimer: number | null = null

function flashVerNote(txt: string) {
  verNote.value = txt
  if (noteTimer) clearTimeout(noteTimer)
  if (txt) noteTimer = window.setTimeout(() => (verNote.value = ''), 3200)
}

async function checkUpdate(force = false) {
  if (verChecking.value || verUpdating.value || restartRequired.value) return
  verChecking.value = true
  try {
    const r = await fetch(`/api/oauth/update/check?force=${force ? '1' : '0'}`, { cache: 'no-store' })
    const j = await r.json().catch(() => ({}))
    if (r.ok && j) {
      verInfo.value = { ...verInfo.value, ...j }
      if (force) {
        if (!j.ok) flashVerNote(j.error || '检查失败')
        else if (!j.has_update) flashVerNote('已是最新')
      }
    }
  } catch {
    if (force) flashVerNote('检查失败')
  } finally {
    verChecking.value = false
  }
}

async function applyUpdate() {
  if (verUpdating.value || restartRequired.value) return
  if (noteTimer) clearTimeout(noteTimer)
  verUpdating.value = true
  verNote.value = '更新中…'
  try {
    const r = await fetch('/api/oauth/update/apply', { method: 'POST', headers: { 'X-Harbor-Update': '1' } })
    if (!r.ok) throw new Error('触发更新失败')
    await watchUpdate()
  } catch {
    flashVerNote('触发更新失败')
    verUpdating.value = false
  }
}

async function watchUpdate(resume = false) {
  for (let k = 0; k < 240; k++) {
    if (k || !resume) await new Promise((resolve) => setTimeout(resolve, 1500))
    try {
      const response = await fetch('/api/oauth/update/status', { cache: 'no-store' })
      if (!response.ok) throw new Error()
      const st = (await response.json()).state
      if (resume && !k && !st?.running && st?.stage !== 'restart_required') return
      if (!st) continue
      verUpdating.value = !!st.running
      verNote.value = st.message || ''
      if (st.running) continue
      if (st.stage === 'restart_required') {
        restartRequired.value = true
        verInfo.value.has_update = false
        window.alert(`${st.message}\n备份目录：${st.backup}`)
      } else if (st.stage === 'restarting') {
        setTimeout(() => window.location.reload(), 2600)
      } else if (!st.ok) {
        window.alert(st.message || '更新失败')
        verNote.value = ''
      } else {
        flashVerNote(st.message)
        await checkUpdate()
      }
      return
    } catch {
      if (resume && !k) return
      if (!verInfo.value.source_update) {
        verNote.value = '正在重新连接…'
        setTimeout(() => window.location.reload(), 3000)
        return
      }
      verNote.value = '正在重新连接…'
    }
  }
  verUpdating.value = false
  verNote.value = '状态未知，请刷新查看更新结果'
}

async function refresh() {
  try {
    const r = await fetch('/api/accounts/stats')
    if (r.status === 401) {
      window.location.href = '/'
      return
    }
    if (r.ok) counts.value = await r.json()
  } catch {
    /* 后端没起也不用报错 */
  } finally {
    // 首帧数据到位才撤掉骨架，避免白屏
    ready.value = true
  }
}

onMounted(() => {
  loadAuthMe()
  refresh()
  statsTimer = window.setInterval(refresh, 5000)
  checkUpdate(false).then(() => {
    if (verInfo.value.source_update && !verUpdating.value) watchUpdate(true)
  })
  verTimer = window.setInterval(() => checkUpdate(false), 1800000)
})

onUnmounted(() => {
  if (statsTimer) clearInterval(statsTimer)
  if (verTimer) clearInterval(verTimer)
  if (noteTimer) clearTimeout(noteTimer)
})
</script>

<template>
  <div v-if="!ready" id="boot">
    <div class="b-side"></div>
    <div class="b-main">
      <div class="b-bar s"></div>
      <div class="b-card"></div>
      <div class="b-card"></div>
    </div>
  </div>
  <div v-else class="app">
    <div class="overlay" :class="{ show: sidebarOpen }" @click="sidebarOpen = false"></div>
    <aside class="sidebar" :class="{ open: sidebarOpen }" aria-label="主导航">
      <div class="brand">
        <div class="brand-mark brand-mark-img">
          <img src="/logo-160.png" alt="恶小梦" />
        </div>
        <div class="brand-text">
          <div class="brand-name">恶小梦</div>
          <div class="brand-meta">HARBOR</div>
        </div>
      </div>

      <nav class="nav">
        <div class="nav-group">{{ tf('nav.group.run', {}) }}</div>
        <RouterLink to="/" exact-active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="2.75" y="2.75" width="6" height="6" rx="1.2" /><rect x="11.25" y="2.75" width="6" height="6" rx="1.2" /><rect x="2.75" y="11.25" width="6" height="6" rx="1.2" /><rect x="11.25" y="11.25" width="6" height="6" rx="1.2" /></svg>
          <span>{{ tf('nav.workbench', {}) }}</span>
        </RouterLink>
        <RouterLink to="/async" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 5h10M3 10h14M3 15h8" /><circle cx="16" cy="5" r="1.5" /></svg>
          <span>{{ tf('nav.async', {}) }}</span>
          <span class="pill">Q1–Q6</span>
        </RouterLink>

        <div class="nav-group">{{ tf('nav.group.data', {}) }}</div>
        <RouterLink to="/accounts" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="10" cy="6.5" r="3" /><path d="M3.5 17c.7-3.3 3.1-5 6.5-5s5.8 1.7 6.5 5" /></svg>
          <span>{{ tf('nav.accounts', {}) }}</span>
          <span class="pill">{{ counts.mfa + counts.plain }}</span>
        </RouterLink>
        <RouterLink to="/phone" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="2.75" width="14" height="14.5" rx="2" /><path d="M6.5 6.5h7M6.5 10h4" /><path d="M8 14.25h4" /></svg>
          <span>接码</span>
          <span v-if="counts.no_phone" class="pill">{{ counts.no_phone }}</span>
        </RouterLink>
        <RouterLink to="/phone-stats" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="10" cy="10" r="7.25" /><path d="M2.9 10h14.2M10 2.75c2 2.1 3 4.5 3 7.25s-1 5.15-3 7.25c-2-2.1-3-4.5-3-7.25s1-5.15 3-7.25Z" /></svg>
          <span>接码国家计数</span>
        </RouterLink>
        <RouterLink to="/promo-stats" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10.5 2.75H3.5v7l8.75 8.75a1.4 1.4 0 0 0 2 0l2-2a1.4 1.4 0 0 0 0-2L10.5 2.75Z" /><circle cx="7" cy="7" r="1.25" /></svg>
          <span>优惠国家计数</span>
        </RouterLink>

        <div class="nav-group">自动化</div>
        <RouterLink to="/session-watch" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="10" cy="10" r="7.25" /><path d="M10 5.75V10l3 1.75" /></svg>
          <span>定时会话巡检</span>
        </RouterLink>
        <RouterLink to="/price-watch" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 14.5 7.5 10l3 2.5L17 5.5" /><path d="M13 5.5h4v4" /></svg>
          <span>自动查优惠价</span>
        </RouterLink>
        <RouterLink to="/oauth" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="7" cy="8" r="3.25" /><path d="m9.4 10.4 7.1 7.1M14 14l1.6-1.6M16 16l1.4-1.4" /></svg>
          <span>{{ tf('nav.oauth', {}) }}</span>
        </RouterLink>

        <div class="nav-group">{{ tf('nav.group.config', {}) }}</div>
        <RouterLink to="/settings" active-class="active">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 5.5h14M3 10h14M3 14.5h14" /><circle cx="7" cy="5.5" r="1.75" fill="#fff" /><circle cx="13" cy="10" r="1.75" fill="#fff" /><circle cx="8.5" cy="14.5" r="1.75" fill="#fff" /></svg>
          <span>{{ tf('nav.settings', {}) }}</span>
        </RouterLink>
      </nav>

      <div class="side-foot">
        <div v-if="authUser.enabled && authUser.username" class="side-user">
          <span :title="`Linux.do 信任等级 ${authUser.trust_level}`">@{{ authUser.username }}</span>
          <button class="lang-btn" type="button" @click="logout">退出</button>
        </div>
        <div class="local-status">
          <span class="dot dot-on"></span>
          <span>本地服务运行中</span>
        </div>
        <div class="local-host">127.0.0.1:1321</div>
        <button class="lang-btn" :title="tf('lang.title', {})" type="button" @click="toggleLang">
          {{ lang === 'zh' ? 'EN' : '中文' }}
        </button>
        <span class="side-foot-note">{{ tf('nav.foot', { mfa: counts.mfa, plain: counts.plain }) }}</span>
      </div>
    </aside>

    <div class="shell">
      <header class="topbar">
        <div class="topbar-left">
          <button type="button" class="menu-btn" aria-label="打开导航" @click="sidebarOpen = true">
            <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M3 5.5h14M3 10h14M3 14.5h14" /></svg>
          </button>
          <nav class="crumb" aria-label="面包屑">
            <span>{{ crumb.group }}</span>
            <span class="crumb-sep">/</span>
            <strong>{{ crumb.title }}</strong>
          </nav>
        </div>
        <div class="topbar-right">
          <div class="health">
            <span class="dot dot-on"></span>
            <span>服务健康</span>
          </div>
          <button
            class="version-btn"
            type="button"
            :title="verInfo.has_update ? `发现新版本 ${verInfo.latest_display}，点击重新检查` : '点击检查 GitHub 更新'"
            :disabled="verChecking || verUpdating || restartRequired"
            @click="checkUpdate(true)"
          >
            {{ verChecking ? '检查中…' : verInfo.current_version || 'dev' }}
          </button>
          <span v-if="verNote" class="version-note">{{ verNote }}</span>
          <button
            v-if="verInfo.has_update && !verUpdating"
            class="brand-upd-btn"
            type="button"
            :title="verInfo.commit_msg || `更新至 ${verInfo.latest_display}`"
            @click="applyUpdate"
          >
            一键更新
          </button>
          <div class="user" :title="authUser.enabled ? `Linux.do 信任等级 ${authUser.trust_level}` : '恶小梦'">
            <span class="user-avatar">{{ avatarChar }}</span>
            <span class="user-name">{{ userLabel }}</span>
          </div>
        </div>
      </header>

      <main class="main">
        <div class="main-inner">
          <RouterView />
        </div>
      </main>
    </div>
  </div>
</template>
