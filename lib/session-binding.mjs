import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, writeFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { homedir } from 'node:os'
import { join, win32 } from 'node:path'
import { dshHome } from './home.mjs'

const uuid = '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
const source = new RegExp('^antigravity/(' + uuid + ')$')
const codex = new RegExp('^codex/' + uuid + '$')
const dshId = new RegExp('^session-' + uuid + '$')

function directory(from) {
  const match = source.exec(from)
  if (!match) throw Error('需要完整 Antigravity 来源地址')
  return join(homedir(), '.magi', 'bindings', match[1])
}

export function readBinding(from) {
  const dir = directory(from)
  const names = existsSync(dir) ? readdirSync(dir) : []
  const name = names.filter(name => /^\d{13}-[0-9a-f-]{36}\.json$/.test(name)).sort().at(-1)
  if (!name) throw Error('当前会话尚未绑定对端')
  return JSON.parse(readFileSync(join(dir,name),'utf8'))
}

export function selectSession(sessions, target) {
  const id = target.startsWith('dsh/') ? target.slice(4) : target
  const matches = sessions.filter(s => dshId.test(s.id) && (dshId.test(id) ? s.id === id : s.title === target))
  if (!matches.length) throw Error('指定项目中没有这个 DSH 会话')
  if (matches.length > 1) throw Error('会话标题重名，请明确选择：' + matches.map(s => s.id + (s.live ? ' 在线' : ' 离线')).join('，'))
  return matches[0]
}

export async function bindSession({from, project, target}) {
  const dir = directory(from)
  let to, title
  if (codex.test(target)) {
    to = target
    project = null
  } else {
    if (!/^[A-Za-z]:[\\/]/.test(project)) throw Error('需要 DSH 项目的 Windows 绝对路径')
    project = win32.normalize(project).replaceAll('\\','/')
    const cfg = JSON.parse(readFileSync(join(dshHome(),'magi.json'),'utf8'))
    const res = await fetch('http://127.0.0.1:' + cfg.port + '/sessions?project=' + encodeURIComponent(project), {
      headers:{authorization:'Bearer ' + cfg.token}, signal:AbortSignal.timeout(15000)
    })
    if (!res.ok) throw Error('无法查询 DSH 项目会话')
    const session = selectSession((await res.json()).sessions ?? [],target)
    to = 'dsh/' + session.id
    title = session.title
  }
  mkdirSync(dir,{recursive:true, mode:0o700})
  const record = {from,to,project,title}
  const stem = join(dir,Date.now() + '-' + randomUUID())
  writeFileSync(stem + '.pending',JSON.stringify(record),{flag:'wx',mode:0o600})
  renameSync(stem + '.pending',stem + '.json')
  const current = readBinding(from)
  if (current.to !== to || current.project !== project) throw Error('同时发生其他绑定，请核对当前对端')
  return {status:'bound', ...current}
}
