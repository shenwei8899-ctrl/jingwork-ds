<template>
  <a-modal
    :open="open"
    title="设置技能分类"
    ok-text="保存分类"
    cancel-text="取消"
    :confirm-loading="saving"
    :ok-button-props="{ disabled: loading || !revision || !!loadError }"
    :cancel-button-props="{ disabled: saving }"
    :closable="!saving"
    :keyboard="!saving"
    :mask-closable="false"
    @ok="save"
    @cancel="emit('update:open', false)"
  >
    <p>{{ skill?.name }}</p>
    <a-alert v-if="error" type="error" :message="error" show-icon style="margin-bottom: 16px" />
    <a-button v-if="loadError || conflict" :disabled="saving" @click="load">
      重新读取最新分类
    </a-button>
    <a-spin :spinning="loading">
      <a-form layout="vertical" style="margin-top: 16px">
        <a-form-item label="技能库" help="客户端按技能库分组；留空则使用默认分组">
          <a-auto-complete
            v-model:value="form.library"
            :options="libraryOptions"
            :disabled="loading || saving || !!loadError"
            placeholder="例如：竞网技能库"
          >
            <a-input :maxlength="120" aria-label="技能库" />
          </a-auto-complete>
        </a-form-item>
        <a-form-item label="业务分类" help="可选择建议分类或输入新分类；留空表示未分类">
          <a-auto-complete
            v-model:value="form.category"
            :options="categoryOptions"
            :disabled="loading || saving || !!loadError"
            placeholder="选择或输入分类"
          >
            <a-input :maxlength="120" aria-label="业务分类" />
          </a-auto-complete>
        </a-form-item>
      </a-form>
    </a-spin>
  </a-modal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { skillApi } from '@/apis/skill_api'
import { SKILL_CATEGORIES } from '@/utils/skillCategories'

const props = defineProps({
  open: Boolean,
  skill: { type: Object, default: null },
  skills: { type: Array, default: () => [] }
})
const emit = defineEmits(['update:open', 'saved'])
const form = reactive({ library: '', category: '' })
const revision = ref('')
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const loadError = ref(false)
const conflict = ref(false)
let requestId = 0
const libraryOptions = computed(() =>
  [...new Set(['竞网技能库', ...props.skills.map((s) => s.library).filter(Boolean)])]
    .map((value) => ({ value }))
)
const categoryOptions = computed(() =>
  [...new Set([...SKILL_CATEGORIES, ...props.skills.map((s) => s.category).filter(Boolean)])]
    .map((value) => ({ value }))
)

const load = async () => {
  const currentRequest = ++requestId
  const slug = props.skill?.slug
  if (!slug) return
  loading.value = true
  revision.value = ''
  error.value = ''
  loadError.value = false
  conflict.value = false
  try {
    const result = await skillApi.getSkillFile(slug, 'SKILL.md')
    if (currentRequest !== requestId) return
    revision.value = result.data.revision
    form.library = result.data.skill?.library || ''
    form.category = result.data.skill?.category || ''
  } catch (e) {
    if (currentRequest !== requestId) return
    loadError.value = true
    error.value = e?.response?.data?.detail || '读取分类失败，请重试'
  } finally {
    if (currentRequest === requestId) loading.value = false
  }
}

const save = async () => {
  if (loading.value || saving.value || !revision.value || loadError.value) return
  saving.value = true
  error.value = ''
  try {
    await skillApi.updateSkillLabels(props.skill.slug, {
      library: form.library.trim(), category: form.category.trim(), expected_revision: revision.value
    })
    message.success('分类已保存，客户端刷新企业技能后生效')
    emit('saved')
    emit('update:open', false)
  } catch (e) {
    conflict.value = e?.response?.status === 409
    error.value = conflict.value
      ? '技能已被其他编辑更新。请记下当前分类，重新读取最新分类后再保存'
      : e?.response?.data?.detail || '保存分类失败，当前输入已保留'
  } finally {
    saving.value = false
  }
}

watch(() => props.open, (open) => {
  if (open) load()
  else { requestId += 1; loading.value = false }
})
</script>
