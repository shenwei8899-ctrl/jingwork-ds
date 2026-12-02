import { test } from 'node:test'
import assert from 'node:assert/strict'
import { matchesSkillCategory, skillCategoryOptions } from '../../src/utils/skillCategories.js'

test('技能库与业务分类组合筛选，未分类单独显示', () => {
  const rows = [
    { library: '竞网技能库', category: 'GEO 优化' },
    { library: '其他库', category: 'GEO 优化' },
    { library: '竞网技能库' }
  ]
  assert.deepEqual(rows.filter((s) => matchesSkillCategory(s, '竞网技能库', 'GEO 优化')), [rows[0]])
  assert.deepEqual(rows.filter((s) => matchesSkillCategory(s, undefined, '__uncategorized__')), [rows[2]])
  assert.equal(rows.filter((s) => matchesSkillCategory(s)).length, 3)
  assert.deepEqual(skillCategoryOptions([...rows, { category: '自定义' }]), [
    { value: 'GEO 优化', label: 'GEO 优化 (2)' },
    { value: '__uncategorized__', label: '未分类 (1)' },
    { value: '自定义', label: '自定义 (1)' }
  ])
})
