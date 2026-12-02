/** 将管理员鉴权字段与自动注入的当前用户 Key 分开显示和保存。 */
export function mcpHeaderFields(headers = {}) {
  const custom = {}
  let authorization = ''
  for (const [name, value] of Object.entries(headers || {})) {
    if (name.toLowerCase() === 'authorization') authorization = value.replace(/^Bearer\s+/i, '')
    else if (name.toLowerCase() !== 'x-linker-api-key') custom[name] = value
  }
  return { authorization, headersText: Object.keys(custom).length ? JSON.stringify(custom, null, 2) : '' }
}

/** 校验自定义请求头，用户 Key 始终由后台在使用时读取。 */
export function buildMcpHeaders({ authorization, headersText }) {
  const headers = headersText.trim() ? JSON.parse(headersText) : {}
  if (!headers || Array.isArray(headers) || typeof headers !== 'object' ||
      Object.values(headers).some(value => typeof value !== 'string')) {
    throw new Error('请求头须为字符串值的 JSON 对象')
  }
  for (const name of Object.keys(headers)) {
    if (['authorization', 'x-linker-api-key'].includes(name.toLowerCase())) {
      throw new Error('Authorization 请使用专用输入框；X-Linker-Api-Key 由后台自动读取')
    }
  }
  const token = authorization.trim().replace(/^Bearer\s+/i, '').trim()
  if (token) headers.Authorization = `Bearer ${token}`
  return headers
}
