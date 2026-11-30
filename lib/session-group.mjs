import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const directory = () => join(homedir(), '.magi', 'groups')
const validName = /^[a-z0-9][a-z0-9-]{0,63}$/
const uuid = '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
const member = new RegExp('^(?:codex/|antigravity/|dsh/session-)' + uuid + '$')
export const projectKey = path => path.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase()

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

function groupsMatching(predicate) {
  if (!existsSync(directory())) return []
  const matches = []
  for (const file of readdirSync(directory())) {
    const name = file.slice(0, -5)
    if (!file.endsWith('.json') || !validName.test(name)) continue
    const config = readGroup(name)
    if (predicate(config)) matches.push(validate(name, config))
  }
  return matches
}

export function projectHasGroups(project) {
  return groupsMatching(g => typeof g?.project === 'string' && projectKey(g.project) === projectKey(project)).length > 0
}

export function directGroup(from, to, crossGroup) {
  if (crossGroup !== undefined) {
    const target = namedGroup(crossGroup)
    if (!target.members.includes(to)) throw Error('收件会话不在明确指定的跨组目标中')
    return target
  }
  const memberships = groupsMatching(g => Array.isArray(g?.members) && (g.members.includes(from) || g.members.includes(to)))
  if (!memberships.length) return null
  const own = memberships.filter(g => g.members.includes(from))
  if (!own.length || !own.every(g => g.members.includes(to))) {
    throw Error('默认仅限本组。只有用户明确要求跨组时才可指定 crossGroup 及目标组')
  }
  return own[0]
}

export function sessionGroup(source, project) {
  const matches = groupsMatching(g => Array.isArray(g?.members) && g.members.includes(source))
  if (!matches.length) return null
  const scoped = project ? matches.filter(g => projectKey(g.project) === projectKey(project)) : matches
  if (scoped.length !== 1) throw Error(scoped.length ? '本会话属于多个三方组，请明确目标：' +
    scoped.map(g => g.name).join('、') : '指定项目与当前会话的三方组不一致')
  return scoped[0]
}
