import { test } from 'node:test'
import { Buffer } from 'node:buffer'
import assert from 'node:assert/strict'
import { submissionFileBytes, submissionFilePreview } from '../../src/components/extensions/skill_submission_files.js'

const submission = {
  content: 'Read references/example.md.',
  package: {
    frontmatter: 'name: meeting-notes\ndescription: Notes',
    files: [
      { path: 'references/example.md', data: Buffer.from('会议结论').toString('base64') },
      { path: 'assets/data.bin', data: 'AP8qAQ==' },
      { path: 'references/long.md', data: Buffer.from('a'.repeat(70000)).toString('base64') }
    ]
  }
}

test('审核文件保留元数据、UTF-8 和二进制字节', () => {
  assert.equal(new TextDecoder().decode(submissionFileBytes(submission, 'SKILL.md')),
    '---\nname: meeting-notes\ndescription: Notes\n---\nRead references/example.md.\n')
  assert.equal(submissionFilePreview(submission, 'references/example.md'), '会议结论')
  assert.deepEqual(submissionFileBytes(submission, 'assets/data.bin'), new Uint8Array([0, 255, 42, 1]))
  assert.match(submissionFilePreview(submission, 'assets/data.bin'), /下载文件后审核/)
  assert.throws(() => submissionFileBytes(submission, 'missing'), /文件不存在/)
})

test('大文本预览截断并保留完整下载内容，兼容纯文本提交', () => {
  assert.match(submissionFilePreview(submission, 'references/long.md'), /预览已截断/)
  assert.equal(submissionFileBytes(submission, 'references/long.md').length, 70000)
  assert.equal(submissionFilePreview({ content: 'Legacy' }, 'SKILL.md'), 'Legacy')
})
