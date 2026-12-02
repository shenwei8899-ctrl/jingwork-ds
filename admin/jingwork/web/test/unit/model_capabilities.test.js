import assert from 'node:assert/strict'
import test from 'node:test'
import {
  modelCapabilityDraft,
  modelCapabilityPayload,
  parseTokenCapacity,
  modelInputTypes
} from '../../src/components/model-management/model_capabilities.js'

test('标准 id-only Models 响应与多模态元数据都能添加为桌面模型', () => {
  assert.deepEqual(modelInputTypes({ id: 'chat', input_modalities: [] }), ['text'])
  assert.deepEqual(modelInputTypes({ input_modalities: ['text', 'audio', 'image', 'video'] }), [
    'text',
    'image'
  ])
  const draft = modelCapabilityDraft({ id: 'chat', input_modalities: [] })
  assert.deepEqual(modelCapabilityPayload(draft).input_modalities, ['text'])
})

test('模型能力从后台回填后能完整保存数值、输入与推理映射', () => {
  const configured = {
    context_length: 1000000,
    max_completion_tokens: 128000,
    input_modalities: ['text', 'image'],
    reasoning_efforts: { off: null, low: 'provider-low', high: 'provider-high' }
  }
  assert.deepEqual(modelCapabilityPayload(modelCapabilityDraft(configured)), configured)
  const draft = modelCapabilityDraft(configured)
  draft.context_length = '1M'
  draft.max_completion_tokens = '128K'
  assert.deepEqual(modelCapabilityPayload(draft), configured)
  draft.reasoning_enabled = false
  assert.equal(modelCapabilityPayload(draft).reasoning_efforts, false)
})

test('Token 容量拒绝小数、非数、负数与输出超过上下文', () => {
  for (const value of ['abc', -1, 0, '12.5', '1e6', Number.MAX_SAFE_INTEGER + 1])
    assert.throws(() => parseTokenCapacity(value))
  assert.equal(parseTokenCapacity('1.5K'), 1500)
  assert.equal(parseTokenCapacity(''), null)
  assert.throws(
    () =>
      modelCapabilityPayload({
        ...modelCapabilityDraft(),
        context_length: 100,
        max_completion_tokens: 101
      }),
    /上下文/
  )
})

test('输入与推理配置的无效组合不能发布', () => {
  assert.throws(
    () => modelCapabilityPayload({ ...modelCapabilityDraft(), input_modalities: [] }),
    /输入类型/
  )
  const draft = { ...modelCapabilityDraft(), reasoning_enabled: true }
  draft.reasoning_rows = [
    { level: 'low', value: 'low' },
    { level: 'low', value: 'duplicate' }
  ]
  assert.throws(() => modelCapabilityPayload(draft), /重复/)
  draft.reasoning_rows = [{ level: 'high', value: '' }]
  assert.throws(() => modelCapabilityPayload(draft), /参数值/)
  draft.reasoning_rows = [{ level: 'off', value: '' }]
  assert.throws(() => modelCapabilityPayload(draft), /非 off/)
})
