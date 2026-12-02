/** 返回完整审核文件字节；预览截断不影响下载内容。 */
export function submissionFileBytes(submission, path) {
  if (path === 'SKILL.md') {
    const header = submission.package?.frontmatter
    return new TextEncoder().encode(header === undefined
      ? submission.content
      : `---\n${header}\n---\n${submission.content}\n`)
  }
  const file = submission.package?.files.find(item => item.path === path)
  if (!file) throw new Error('文件不存在，请重新打开审核详情')
  return Uint8Array.from(atob(file.data), character => character.charCodeAt(0))
}

/** 严格解码文本，二进制文件仅提供下载。 */
export function submissionFilePreview(submission, path) {
  try {
    const text = new TextDecoder('utf-8', { fatal: true }).decode(submissionFileBytes(submission, path))
    if (text.includes('\0')) return '二进制资源，请下载文件后审核。'
    return text.length > 65536
      ? text.slice(0, 65536) + '\n…预览已截断，请下载完整文件后审核。'
      : text
  } catch {
    return '无法显示文本预览，请下载文件后审核。'
  }
}
