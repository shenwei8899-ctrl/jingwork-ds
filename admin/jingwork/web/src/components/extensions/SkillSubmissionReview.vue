<script setup>
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { submissionFileBytes, submissionFilePreview } from './skill_submission_files'
import ExtensionCardGrid from './ExtensionCardGrid.vue'
import InfoCard from '@/components/shared/InfoCard.vue'
import { getSkillIcon } from '@/utils/skill_icon_utils'
import {
  listSkillSubmissions,
  getSkillSubmission,
  reviewSkillSubmission
} from '@/apis/skill_api'

const items = ref([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const query = ref('')
const status = ref('all')
const selected = ref(null)
const comment = ref('')
const detailLoading = ref(false)
const detailError = ref('')
const selectedFile = ref('SKILL.md')
let detailGeneration = 0
const resourcePreview = computed(() => selected.value ? submissionFilePreview(selected.value, selectedFile.value) : '')
const labels = { pending: '待审核', approved: '已发布', rejected: '已拒绝', withdrawn: '已下架' }
const filtered = computed(() => items.value.filter((item) =>
  (status.value === 'all' || item.status === status.value) &&
  `${item.name} ${item.slug} ${item.submitted_by}`.toLowerCase().includes(query.value.toLowerCase())
))

async function load() {
  loading.value = true
  error.value = ''
  try {
    items.value = (await listSkillSubmissions()).data
  } catch (failure) {
    error.value = failure.message || '获取审核列表失败，请重试'
  } finally {
    loading.value = false
  }
}

async function open(item) {
  const generation = ++detailGeneration
  selected.value = item
  selectedFile.value = 'SKILL.md'
  comment.value = item.review_comment || ''
  detailError.value = ''
  detailLoading.value = true
  try {
    const result = await getSkillSubmission(item.id)
    if (generation === detailGeneration && selected.value?.id === item.id) selected.value = result.data
  } catch (failure) {
    if (generation === detailGeneration && selected.value?.id === item.id) detailError.value = failure.message || '读取完整技能内容失败，请关闭后重试'
  } finally {
    if (generation === detailGeneration) detailLoading.value = false
  }
}

async function act(action) {
  busy.value = true
  try {
    const result = await reviewSkillSubmission(selected.value.id, action, comment.value)
    selected.value = result.data
    items.value = items.value.map((item) => item.id === result.data.id ? result.data : item)
    message.success('审核结果已保存')
  } catch (failure) {
    message.error(failure.message || '操作失败，请重试')
  } finally {
    busy.value = false
  }
}

function downloadFile() {
  try {
    const bytes = submissionFileBytes(selected.value, selectedFile.value)
    const url = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }))
    const link = document.createElement('a')
    link.href = url
    link.download = selectedFile.value.split('/').pop()
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (failure) {
    message.error(failure.message || '下载失败，请重新打开审核详情')
  }
}


onMounted(load)
</script>

<template>
  <section class="review-panel" aria-label="桌面 Skill 审核">
    <div class="review-toolbar">
      <h2>桌面上传审核</h2>
      <a-input v-model:value="query" class="review-search" placeholder="搜索名称、标识或提交人" aria-label="搜索提交" />
      <a-select v-model:value="status" class="review-filter" aria-label="审核状态">
        <a-select-option value="all">全部状态</a-select-option>
        <a-select-option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</a-select-option>
      </a-select>
      <a-button :loading="loading" @click="load">刷新</a-button>
    </div>
    <a-alert v-if="error" class="review-error" type="error" :message="error" show-icon />
    <a-spin :spinning="loading">
      <ExtensionCardGrid v-if="filtered.length" :min-width="280" class="review-list">
        <InfoCard
          v-for="item in filtered"
          :key="item.id"
          class="review-card"
          :title="item.name"
          :subtitle="`${item.slug} · ${item.submitted_by}`"
          :description="item.description || '暂无描述'"
          :default-icon="getSkillIcon(item.slug)"
          :tags="[
            ...(item.format === 'package' ? [`${(item.package_files || []).length} 个配套文件`] : [])
          ]"
          @click="open(item)"
        >
          <template #actions>
            <span class="review-state" :data-status="item.status">{{ labels[item.status] }}</span>
          </template>
          <template #tag-actions>
            <a-button type="link" size="small" class="review-open" @click.stop="open(item)">查看与审核</a-button>
          </template>
        </InfoCard>
      </ExtensionCardGrid>
      <div v-else class="review-empty">
        <a-empty v-if="!loading && !error && !filtered.length" description="暂无符合条件的桌面提交" />
      </div>
    </a-spin>
    <a-modal :open="!!selected" title="Skill 内容审核" :footer="null" :width="900" :closable="!busy"
      :mask-closable="!busy" @cancel="selected = null">
      <template v-if="selected">
        <h3>{{ selected.name }} · {{ labels[selected.status] }}</h3>
        <p>提交人 {{ selected.submitted_by }} · {{ selected.created_at }}</p>
        <p class="content-hash">内容 SHA-256 {{ selected.content_hash }}</p>
        <p v-if="detailLoading" role="status">正在读取完整技能内容…</p>
        <a-alert v-if="detailError" type="error" :message="detailError" show-icon />
        <template v-if="selected.package">
          <h3>包内文件</h3>
          <a-select v-model:value="selectedFile" aria-label="查看包内文件" class="package-files">
            <a-select-option value="SKILL.md">SKILL.md（指令正文）</a-select-option>
            <a-select-option v-for="file in selected.package_files" :key="file.path" :value="file.path">
              {{ file.path }} · {{ file.bytes }} bytes{{ file.executable ? ' · 可执行' : '' }}
            </a-select-option>
          </a-select>
          <details><summary>SKILL.md 元数据</summary><pre class="skill-source">{{ selected.package.frontmatter }}</pre></details>
        </template>
        <a-button :disabled="detailLoading || !!detailError" @click="downloadFile">下载当前完整文件</a-button>
        <pre class="skill-source">{{ resourcePreview }}</pre>
        <label for="skill-review-comment">审核意见（拒绝或下架时必填）</label>
        <a-textarea id="skill-review-comment" v-model:value="comment" :maxlength="2000" :rows="3" :disabled="busy" />
        <p v-if="selected.reviewed_at">最近审核 {{ selected.reviewed_at }}</p>
        <div class="review-actions">
          <a-button :disabled="busy || detailLoading || !!detailError || !comment.trim()" @click="act('rejected')">拒绝</a-button>
          <a-button danger :disabled="busy || detailLoading || !!detailError || !comment.trim() || selected.status !== 'approved'" @click="act('withdrawn')">下架</a-button>
          <a-button type="primary" :disabled="busy || detailLoading || !!detailError || selected.status === 'approved'"
            @click="act('approved')">审核通过并发布</a-button>
        </div>
        <p v-if="busy" role="status">正在处理，请稍候…</p>
      </template>
    </a-modal>
  </section>
</template>

<style scoped>
.review-panel { margin-top: 16px; border-bottom: 1px solid var(--gray-150); }
.review-toolbar, .review-actions { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
.review-toolbar { padding: 0 var(--page-padding); }
.review-toolbar h2 { font-size: 14px; font-weight: 500; margin: 0 auto 0 0; color: var(--gray-600); }
.review-search { width: 260px; max-width: 100%; }
.review-filter { width: 140px; }
.review-error { margin: 16px var(--page-padding) 0; }
.review-empty { padding: 16px var(--page-padding); }
.review-card { min-width: 0; }
.review-state { color: var(--gray-600); font-size: 12px; white-space: nowrap; }
.review-state[data-status='pending'] { color: var(--color-warning-900); }
.review-state[data-status='rejected'] { color: var(--color-error-700); }
.review-open { height: 20px; padding: 0; font-size: 12px; line-height: 20px; }
.content-hash { color: var(--gray-600); font-size: 13px; overflow-wrap: anywhere; }
.skill-source { max-height: 280px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; padding: 16px; background: var(--gray-50); border: 1px solid var(--gray-150); }
.package-files { width: 100%; margin-bottom: 12px; }
.review-actions { justify-content: flex-end; margin-top: 16px; }
@media (max-width: 768px) {
  .review-toolbar h2 { flex-basis: 100%; }
  .review-search { flex: 1 1 180px; width: auto; min-width: 0; }
  .review-filter { flex: 0 0 120px; }
}
</style>
