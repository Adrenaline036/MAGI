import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const directory = () => join(homedir(), '.magi', 'groups')
const validName = /^[a-z0-9][a-z0-9-]{0,63}$/
const uuid = '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
const member = new RegExp('^(?:codex/|antigravity/|dsh/session-)' + uuid + '$')
const projectKey = path => path.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase()

function readGroup(name) {
  if (typeof name !== 'string' || !validName.test(name)) throw Error('无效的组名')
  return JSON.parse(readFileSync(join(directory(), name + '.json'), 'utf8'))
}

function validate(name, config) {
  const {members, project} = config
  if (!Array.isArray(members) || members.length !== 3 ||
      !members.every(value => typeof value === 'string' && member.test(value)) ||
      new Set(members.map(value => value.split('/')[0])).size !== 3 ||
      typeof project !== 'string' || !project.trim()) throw Error('三方组配置无效：' + name)
  return {name, members, project}
}

export function namedGroup(name) {
  return validate(name, readGroup(name))
}

export function sessionGroup(source, project) {
  if (!source || !existsSync(directory())) return null
  const matches = []
  for (const file of readdirSync(directory())) {
    const name = file.slice(0, -5)
    if (!file.endsWith('.json') || !validName.test(name)) continue
    const config = readGroup(name)
    if (Array.isArray(config?.members) && config.members.includes(source)) matches.push(validate(name, config))
  }
  if (!matches.length) return null
  const scoped = project ? matches.filter(g => projectKey(g.project) === projectKey(project)) : matches
  if (scoped.length !== 1) throw Error(scoped.length ? '本会话属于多个三方组，请明确目标：' +
    scoped.map(g => g.name).join('、') : '指定项目与当前会话的三方组不一致')
  return scoped[0]
}
