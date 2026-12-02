/** Editable model capabilities shared by the management form and its payload validation. */
export const REASONING_LEVELS = ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']

/** Project discovered or legacy capabilities to input types supported by Desktop. */
export function modelInputTypes(model = {}) {
  const declared = model.input_modalities || model.extra?.input_modalities || []
  const supported = Array.isArray(declared)
    ? declared.filter((value) => value === 'text' || value === 'image')
    : []
  return supported.length ? [...new Set(supported)] : ['text']
}

/** Parse an optional token capacity, including decimal K/M suffixes. */
export function parseTokenCapacity(value) {
  if (value === null || value === undefined || String(value).trim() === '') return null
  const match = String(value)
    .trim()
    .match(/^(\d+(?:\.\d+)?)\s*([kKmM]?)$/)
  const factor = { '': 1, k: 1000, m: 1000000 }
  const result = match ? Number(match[1]) * factor[match[2].toLowerCase()] : NaN
  if (!Number.isSafeInteger(result) || result <= 0)
    throw new Error('Token 数必须为正整数，可使用 K 或 M（K=1000，M=1000000）')
  return result
}

/** Build local editing rows without adding form-only fields to saved models. */
export function modelCapabilityDraft(model = {}) {
  const efforts = model.reasoning_efforts
  return {
    context_length: model.context_length ?? null,
    max_completion_tokens: model.max_completion_tokens ?? null,
    input_modalities: modelInputTypes(model),
    reasoning_enabled: !!efforts && typeof efforts === 'object',
    reasoning_rows:
      efforts && typeof efforts === 'object'
        ? Object.entries(efforts).map(([level, value]) => ({ level, value: value ?? '' }))
        : [
            { level: 'low', value: 'low' },
            { level: 'medium', value: 'medium' },
            { level: 'high', value: 'high' }
          ]
  }
}

/** Validate model limits and unique reasoning mappings before publishing configuration. */
export function modelCapabilityPayload(draft) {
  const context = parseTokenCapacity(draft.context_length)
  const output = parseTokenCapacity(draft.max_completion_tokens)
  if (context && output && output > context) throw new Error('最大输出 Token 数不能大于上下文窗口')
  const input = [...new Set(draft.input_modalities)]
  if (!input.length || input.some((value) => !['text', 'image'].includes(value)))
    throw new Error('请至少选择一种输入类型')
  const efforts = {}
  if (draft.reasoning_enabled) {
    for (const row of draft.reasoning_rows) {
      if (!REASONING_LEVELS.includes(row.level) || Object.hasOwn(efforts, row.level))
        throw new Error('推理档位无效或重复')
      const value = row.value.trim()
      if (!value && row.level !== 'off') throw new Error('请填写每个推理档位的 API 参数值')
      efforts[row.level] = value || null
    }
    if (!Object.keys(efforts).some((level) => level !== 'off'))
      throw new Error('请至少添加一个非 off 的推理档位')
  }
  return {
    context_length: context,
    max_completion_tokens: output,
    input_modalities: input,
    reasoning_efforts: draft.reasoning_enabled ? efforts : false
  }
}
