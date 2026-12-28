<script setup lang="ts">
import DesignSelect from '../components/DesignSelect.vue'
import ColorModeSelect from '../components/ColorModeSelect.vue'
import ClockWeather from '../components/ClockWeather.vue'
import { computed, ref } from 'vue'
import { ArchiveX, BarChart3, Book, ChevronRight, CopyMinus, Download, LogOut, MessageSquare, Palette, Settings, Smartphone, Sparkles, Tags, Users } from 'lucide-vue-next'
import { authState, logout } from '../auth'
import { PageHeader, SectionHeader, UiButton, UiCard, UiModal, UiSegmented, type SegmentedOption } from '../components/ui'
import { applyDensity, DENSITY_OPTIONS, densityState, type VisualDensity } from '../density'
import { assistantPanelStore } from '../stores/assistantPanelStore'

const standalone = window.matchMedia('(display-mode: standalone)').matches || (navigator as Navigator & { standalone?: boolean }).standalone === true
const logoutConfirmOpen = ref(false)
const densityOptions: SegmentedOption<VisualDensity>[] = DENSITY_OPTIONS.map(option => ({
  value: option.id,
  label: option.shortLabel,
}))
const densityModel = computed<VisualDensity>({
  get: () => densityState.density,
  set: value => applyDensity(value),
})
interface MoreLinkItem {
  to?: string
  label: string
  hint: string
  icon: typeof ArchiveX
  group: string
  action?: () => void
}
const links: MoreLinkItem[] = [
  { to: '/downloads', label: '下载任务', hint: '查看服务器下载进度', icon: Download, group: 'tools' },
  { to: '/?worth=1&sort=watch_days', label: '推荐收藏', hint: '多次回看但尚未收藏的作品', icon: Sparkles, group: 'library' },
  { to: '/creators', label: '作者', hint: '浏览关注的创作者', icon: Book, group: 'library' },
  { to: '/tags', label: '标签', hint: '按标签整理媒体', icon: Tags, group: 'library' },
  { to: '/stats', label: '数据看板', hint: '查看媒体库概览', icon: BarChart3, group: 'tools' },
  { to: '/live2d', label: 'HE Viewer', hint: '碧蓝航线、棕色尘埃 2、交错战线', icon: Palette, group: 'library' },
  { to: '/settings', label: '设置', hint: '目录、同步与外观', icon: Settings, group: 'tools' },
]
const adminLinks: MoreLinkItem[] = [
  { to: '/discarded', label: '丢弃记录', hint: '管理已删除内容与下载拦截', icon: ArchiveX, group: 'admin' },
  { label: '媒体库管家', hint: '右侧栏聊天查询与确认整理建议', icon: MessageSquare, group: 'admin', action: () => assistantPanelStore.open() },
  { to: '/dedup', label: '重复媒体管理', hint: '检测并合并重复内容', icon: CopyMinus, group: 'admin' },
  { to: '/users', label: '用户管理', hint: '管理登录账号', icon: Users, group: 'admin' },
]
const groups = computed(() => [
  { key: 'library', title: '浏览', items: links.filter(link => link.group === 'library') },
  { key: 'tools', title: '工具', items: links.filter(link => link.group === 'tools') },
  ...(authState.user?.is_admin ? [{ key: 'admin', title: '管理', items: adminLinks }] : []),
])
const userInitial = computed(() => (authState.user?.username?.trim()[0] || '?').toUpperCase())
const confirmSignOut = () => {
  logoutConfirmOpen.value = false
  void logout()
}
</script>

<template>
  <div class="he-more-page min-h-full">
    <PageHeader title="更多" description="HE Manager · 个人媒体中心" />

    <div class="page-gutter pb-12">
      <div class="page-container">
        <div class="max-w-[960px] space-y-7">
          <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <UiCard padding="sm" class="flex items-center gap-3">
              <div class="grid size-11 shrink-0 place-items-center rounded-2xl bg-accent/15 text-body font-semibold text-accent-glow ring-1 ring-inset ring-accent/25" aria-hidden="true">{{ userInitial }}</div>
              <div class="min-w-0 flex-1">
                <p class="truncate text-body font-semibold text-ink">{{ authState.user?.username }}</p>
                <p class="mt-0.5 text-meta text-subtle">{{ authState.user?.is_admin ? '管理员' : '普通用户' }}</p>
              </div>
              <UiButton variant="ghost" size="sm" class="hover:!bg-danger/12 hover:!text-danger" @click="logoutConfirmOpen = true">
                <template #icon><LogOut :size="14" /></template>
                退出登录
              </UiButton>
            </UiCard>
            <ClockWeather />
          </div>

          <section>
            <SectionHeader title="外观与舒适度" as="h2" description="调整明暗主题与画廊排版密度，自动记住你的偏好" />
            <div class="space-y-3">
              <DesignSelect />
              <ColorModeSelect />
              <UiCard padding="sm" class="space-y-2">
                <p class="text-meta font-medium text-muted">布局舒适度</p>
                <UiSegmented v-model="densityModel" label="布局舒适度" :options="densityOptions" block />
              </UiCard>
            </div>
          </section>

          <section v-for="group in groups" :key="group.key">
            <SectionHeader :title="group.title" as="h2" />
            <div class="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <template v-for="link in group.items" :key="link.label">
                <router-link
                  v-if="link.to"
                  :to="link.to"
                  class="group flex min-h-16 items-center gap-3 rounded-2xl squircle border border-line bg-surface px-4 py-3 shadow-[inset_0_1px_0_var(--he-border-specular)] transition-[background-color,border-color] duration-150 hover:border-line-strong hover:bg-surface-2 focus-ring"
                >
                  <span class="grid size-10 shrink-0 place-items-center rounded-xl border border-line bg-surface-2 text-muted transition-colors group-hover:border-accent/35 group-hover:text-accent-glow" aria-hidden="true">
                    <component :is="link.icon" :size="18" />
                  </span>
                  <span class="min-w-0 flex-1">
                    <span class="block truncate text-body font-medium text-ink">{{ link.label }}</span>
                    <span class="mt-0.5 block truncate text-meta text-subtle">{{ link.hint }}</span>
                  </span>
                  <ChevronRight :size="17" class="shrink-0 text-faint transition-transform duration-150 group-hover:translate-x-0.5 group-hover:text-muted" aria-hidden="true" />
                </router-link>
                <button
                  v-else
                  type="button"
                  class="group flex min-h-16 w-full items-center gap-3 rounded-2xl squircle border border-line bg-surface px-4 py-3 text-left shadow-[inset_0_1px_0_var(--he-border-specular)] transition-[background-color,border-color] duration-150 hover:border-line-strong hover:bg-surface-2 focus-ring"
                  @click="link.action?.()"
                >
                  <span class="grid size-10 shrink-0 place-items-center rounded-xl border border-line bg-surface-2 text-muted transition-colors group-hover:border-accent/35 group-hover:text-accent-glow" aria-hidden="true">
                    <component :is="link.icon" :size="18" />
                  </span>
                  <span class="min-w-0 flex-1">
                    <span class="block truncate text-body font-medium text-ink">{{ link.label }}</span>
                    <span class="mt-0.5 block truncate text-meta text-subtle">{{ link.hint }}</span>
                  </span>
                  <ChevronRight :size="17" class="shrink-0 text-faint transition-transform duration-150 group-hover:translate-x-0.5 group-hover:text-muted" aria-hidden="true" />
                </button>
              </template>
            </div>
          </section>

          <details v-if="!standalone" class="group rounded-2xl squircle border border-line bg-surface shadow-[inset_0_1px_0_var(--he-border-specular)]">
            <summary class="flex min-h-14 cursor-pointer list-none items-center gap-3 rounded-2xl px-4 py-3 focus-ring-inset [&::-webkit-details-marker]:hidden">
              <span class="grid size-9 shrink-0 place-items-center rounded-xl bg-surface-2 text-muted" aria-hidden="true"><Smartphone :size="18" /></span>
              <span class="min-w-0 flex-1">
                <span class="block text-body font-medium text-ink">添加到 iPhone 主屏幕</span>
                <span class="mt-0.5 block text-meta text-subtle">像 App 一样全屏打开</span>
              </span>
              <ChevronRight :size="18" class="shrink-0 text-faint transition-transform duration-150 group-open:rotate-90" aria-hidden="true" />
            </summary>
            <div class="border-t border-line px-4 pt-3 pb-4">
              <ol class="list-decimal space-y-1.5 pl-5 text-body leading-relaxed text-muted"><li>用 Safari 打开当前 HE Manager 地址。</li><li>点击「分享」，选择「添加到主屏幕」。</li><li>若有「作为 Web App 打开」选项，保持开启，然后点「添加」。</li></ol>
              <p class="mt-3 text-meta text-subtle">从桌面图标打开即可使用，无需开发者模式。手机需要能连接到服务器；首次打开可能需要重新登录。</p>
            </div>
          </details>
        </div>
      </div>
    </div>

    <UiModal v-model:open="logoutConfirmOpen" title="退出登录" description="确定要退出当前账号吗？" size="sm">
      <p class="text-body text-muted">退出后需要重新输入账号密码才能继续访问媒体库。</p>
      <template #footer>
        <UiButton variant="ghost" autofocus @click="logoutConfirmOpen = false">取消</UiButton>
        <UiButton variant="danger" @click="confirmSignOut">退出登录</UiButton>
      </template>
    </UiModal>
  </div>
</template>
