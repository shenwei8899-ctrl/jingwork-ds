/** 企业技能的建议分类；包内的自定义分类同时可用。 */
export const SKILL_CATEGORIES = [
  '客户情报与获客', '销售与客户管理', 'GEO 优化', '广告投放与分析', '高德商户业务',
  '内容创作', '直播运营', '办公与数据工具', '企业 AI 与流程', '学习与培训', '开发与技能工具'
]

/** 按技能库和分类筛选，空分类单独作为未分类处理。 */
export const matchesSkillCategory = (skill, library, category) =>
  (!library || skill.library === library) &&
  (!category || (category === '__uncategorized__' ? !skill.category : skill.category === category))

/** 按建议顺序展示已有分类，再追加自定义分类。 */
export const skillCategoryOptions = (skills) => {
  const counts = new Map()
  for (const skill of skills) {
    const key = skill.category || '__uncategorized__'
    counts.set(key, (counts.get(key) || 0) + 1)
  }
  const order = [...SKILL_CATEGORIES, ...counts.keys()]
  return [...new Set(order)].filter((value) => counts.has(value)).map((value) => ({
    value, label: `${value === '__uncategorized__' ? '未分类' : value} (${counts.get(value)})`
  }))
}
