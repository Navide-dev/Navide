// Decision d5 (W6): a Navide plugin installed from a `.vsix` file whose digest
// Navide blocks after the install. Every local install records the file's
// digest (`PluginLocalTrustRecord.artifactDigest`); each load and each trust
// refresh checks it against the root-signed `blockedDigests`, and the reason
// decides what happens:
//
// - `security`: disabled through the existing quarantine (the load-time
//   verifier refuses it), and the user is told why. It can be removed, never
//   enabled again: enabling re-verifies, which refuses it.
// - `admin`, `qualification-revoked`, and an entry with no reason (or one this
//   release does not know): one warning, where the user keeps using, disables
//   or removes it. The installed list keeps labelling it.
// - `developer-withdrawn`: the installed list labels it; nothing else.
//
// 0.2.28: a Testplace build installed from the Registry is checked too, by the
// digest its receipt names, for `testplace-withdrawn` only (every other reason
// keeps applying to local installs alone). It warns once like `admin`: it
// keeps running until the tester chooses; nothing is disabled for it.

import { readFileSync, renameSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { hostStrings, type HostStringTable, type SupportedLocale } from '../hostLocale'
import { revealUnsafeLineText } from '../../shared/pluginAgentTools'
import { digestBlock, type LocalBlockReason, type LocalInstallTrustMetadata } from './pluginLocalInstallTrust'
import type { PluginLocalTrustRecord } from './pluginLocalTrust'

export type DigestBlockAction = 'disable' | 'warn' | 'label'

export interface LocalDigestBlock {
  digest: string
  /** Null when the list names no reason, or one this release does not know. */
  reason: LocalBlockReason | null
  action: DigestBlockAction
}

export function digestBlockAction(reason: LocalBlockReason | null): DigestBlockAction {
  if (reason === 'security') return 'disable'
  if (reason === 'developer-withdrawn') return 'label'
  return 'warn'
}

/** The block on the `.vsix` a local trust record was installed from, or null.
 * A record written before d5 names the file only through A3 signer evidence;
 * one with neither cannot be checked. */
export function recordDigestBlock(
  record: PluginLocalTrustRecord,
  trust: LocalInstallTrustMetadata | null,
): LocalDigestBlock | null {
  const digest = record.artifactDigest ?? record.signer?.artifactDigest
  if (!digest) return null
  const block = digestBlock(trust, digest)
  return block ? { digest, reason: block.reason, action: digestBlockAction(block.reason) } : null
}

/** The quarantine reason a `security` block gives at load. */
export function securityBlockReason(pluginId: string): string {
  return `LOCAL_DIGEST_BLOCKED: the file ${pluginId} was installed from was taken down by Navide for a security reason`
}

export const DIGEST_BLOCK_NOTICES_NAME = '.navide-digest-block-notices.json'

/** Which blocks the user was already told about, so each warning is shown
 * once: keyed by plugin id and digest, holding the reason it was shown for (a
 * changed reason, say admin to security, is shown again). */
export class DigestBlockNoticeStore {
  private readonly path: string

  constructor(pluginsRoot: string) {
    this.path = join(pluginsRoot, DIGEST_BLOCK_NOTICES_NAME)
  }

  private read(): Record<string, string> {
    try {
      const parsed = JSON.parse(readFileSync(this.path, 'utf8')) as unknown
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return {}
      return Object.fromEntries(Object.entries(parsed).filter(([, value]) => typeof value === 'string')) as Record<string, string>
    } catch {
      return {}
    }
  }

  private static key(pluginId: string, digest: string): string {
    return `${pluginId}@${digest}`
  }

  shown(pluginId: string, block: LocalDigestBlock): boolean {
    return this.read()[DigestBlockNoticeStore.key(pluginId, block.digest)] === (block.reason ?? 'none')
  }

  record(pluginId: string, block: LocalDigestBlock): void {
    const notices = { ...this.read(), [DigestBlockNoticeStore.key(pluginId, block.digest)]: block.reason ?? 'none' }
    const temporary = `${this.path}.tmp`
    writeFileSync(temporary, JSON.stringify(notices, null, 2), { mode: 0o600 })
    renameSync(temporary, this.path)
  }
}

export interface DigestBlockPrompt {
  pluginId: string
  version: string
  reason: LocalBlockReason | null
  action: 'disable' | 'warn'
  /** A Testplace build installed from the Registry, not from a file. */
  testBuild?: true
}

export type DigestBlockChoice = 'keep' | 'disable' | 'remove'

interface DigestBlockStrings {
  title: string
  testBuildTitle: string
  warned: (plugin: string) => string
  testBuildWarned: (plugin: string) => string
  disabled: (plugin: string) => string
  reasons: Record<LocalBlockReason | 'none', (publisher: string) => string>
  warnedDetail: string
  disabledDetail: string
  warnButtons: [string, string, string]
  disabledButtons: [string, string]
}

const STRINGS: HostStringTable<DigestBlockStrings> = {
  'zh-TW': {
    title: 'Navide 外掛已被封鎖',
    testBuildTitle: '測試版已撤回',
    warned: (plugin) => `你從檔案安裝的 Navide 外掛 ${plugin} 已列入 Navide 的封鎖清單。`,
    testBuildWarned: (plugin) => `你安裝的 Navide 外掛測試版 ${plugin} 已被撤回。`,
    disabled: (plugin) => `Navide 已停用你從檔案安裝的 Navide 外掛 ${plugin}。`,
    reasons: {
      security: () => 'Navide 因安全問題下架了這一份檔案。',
      admin: () => 'Navide 已下架這一份檔案。',
      'qualification-revoked': (publisher) => `Navide 已撤銷發佈者 ${publisher} 的開發者資格。`,
      'developer-withdrawn': () => '這一份檔案已由開發者撤回。',
      'testplace-withdrawn': () => '開發者或 Navide 已撤回這個 Testplace 測試版。',
      none: () => 'Navide 已把這一份檔案列入封鎖清單，沒有註明原因。',
    },
    warnedDetail: '它目前仍在執行。你可以繼續使用、停用或移除；「設定 → Navide 外掛」的清單會一直標示它已被封鎖。',
    disabledDetail: '它無法再啟用。按「移除」可以刪除它。',
    warnButtons: ['繼續使用', '停用', '移除'],
    disabledButtons: ['確定', '移除'],
  },
  'en-US': {
    title: 'Navide plugin blocked',
    testBuildTitle: 'Test build withdrawn',
    warned: (plugin) => `The Navide plugin ${plugin}, which you installed from a file, is on Navide's blocked list.`,
    testBuildWarned: (plugin) => `The test build of the Navide plugin ${plugin} you installed was withdrawn.`,
    disabled: (plugin) => `Navide disabled the Navide plugin ${plugin}, which you installed from a file.`,
    reasons: {
      security: () => 'Navide took this file down for a security reason.',
      admin: () => 'Navide took this file down.',
      'qualification-revoked': (publisher) => `Navide revoked the developer qualification of its publisher ${publisher}.`,
      'developer-withdrawn': () => 'Its developer withdrew this file.',
      'testplace-withdrawn': () => 'Its developer or Navide withdrew this Testplace build.',
      none: () => 'Navide put this file on its blocked list without giving a reason.',
    },
    warnedDetail: 'It still runs. You can keep using it, disable it or remove it; Settings → Navide Plugins keeps showing that it is blocked.',
    disabledDetail: 'It cannot be enabled again. Choose Remove to delete it.',
    warnButtons: ['Keep using', 'Disable', 'Remove'],
    disabledButtons: ['OK', 'Remove'],
  },
  'ja-JP': {
    title: 'Navide プラグインがブロックされました',
    testBuildTitle: 'テストビルドが取り下げられました',
    warned: (plugin) => `ファイルからインストールした Navide プラグイン ${plugin} が Navide のブロックリストに追加されました。`,
    testBuildWarned: (plugin) => `インストールした Navide プラグインのテストビルド ${plugin} が取り下げられました。`,
    disabled: (plugin) => `ファイルからインストールした Navide プラグイン ${plugin} を Navide が無効にしました。`,
    reasons: {
      security: () => 'Navide がセキュリティ上の理由でこのファイルを取り下げました。',
      admin: () => 'Navide がこのファイルを取り下げました。',
      'qualification-revoked': (publisher) => `Navide が発行者 ${publisher} の開発者資格を取り消しました。`,
      'developer-withdrawn': () => '開発者がこのファイルを取り下げました。',
      'testplace-withdrawn': () => '開発者または Navide がこの Testplace ビルドを取り下げました。',
      none: () => 'Navide は理由を示さずにこのファイルをブロックリストに追加しました。',
    },
    warnedDetail: 'まだ動作しています。使い続ける、無効にする、削除する、のいずれかを選べます。「設定 → Navide プラグイン」の一覧には、ブロックされていることが表示され続けます。',
    disabledDetail: '再び有効にすることはできません。「削除」を選ぶと削除できます。',
    warnButtons: ['使い続ける', '無効にする', '削除'],
    disabledButtons: ['OK', '削除'],
  },
  'zh-CN': {
    title: 'Navide 插件已被封锁',
    testBuildTitle: '测试版已撤回',
    warned: (plugin) => `你从文件安装的 Navide 插件 ${plugin} 已列入 Navide 的封锁清单。`,
    testBuildWarned: (plugin) => `你安装的 Navide 插件测试版 ${plugin} 已被撤回。`,
    disabled: (plugin) => `Navide 已禁用你从文件安装的 Navide 插件 ${plugin}。`,
    reasons: {
      security: () => 'Navide 因安全问题下架了这一份文件。',
      admin: () => 'Navide 已下架这一份文件。',
      'qualification-revoked': (publisher) => `Navide 已撤销发布者 ${publisher} 的开发者资格。`,
      'developer-withdrawn': () => '这一份文件已由开发者撤回。',
      'testplace-withdrawn': () => '开发者或 Navide 已撤回这个 Testplace 测试版。',
      none: () => 'Navide 已把这一份文件列入封锁清单，没有注明原因。',
    },
    warnedDetail: '它目前仍在运行。你可以继续使用、禁用或移除；“设置 → Navide 插件”的列表会一直标示它已被封锁。',
    disabledDetail: '它无法再启用。点“移除”可以删除它。',
    warnButtons: ['继续使用', '禁用', '移除'],
    disabledButtons: ['确定', '移除'],
  },
  'ko-KR': {
    title: 'Navide 플러그인이 차단됨',
    testBuildTitle: '테스트 빌드 철회됨',
    warned: (plugin) => `파일로 설치한 Navide 플러그인 ${plugin}이(가) Navide 차단 목록에 올랐어요.`,
    testBuildWarned: (plugin) => `설치한 Navide 플러그인의 테스트 빌드 ${plugin}이(가) 철회됐어요.`,
    disabled: (plugin) => `파일로 설치한 Navide 플러그인 ${plugin}을(를) Navide가 사용 중지했어요.`,
    reasons: {
      security: () => 'Navide가 보안 문제로 이 파일을 내렸어요.',
      admin: () => 'Navide가 이 파일을 내렸어요.',
      'qualification-revoked': (publisher) => `Navide가 게시자 ${publisher}의 개발자 자격을 취소했어요.`,
      'developer-withdrawn': () => '개발자가 이 파일을 철회했어요.',
      'testplace-withdrawn': () => '개발자 또는 Navide가 이 Testplace 빌드를 철회했어요.',
      none: () => 'Navide가 이유를 밝히지 않고 이 파일을 차단 목록에 올렸어요.',
    },
    warnedDetail: '아직 실행 중이에요. 계속 사용하거나, 사용을 중지하거나, 제거할 수 있어요. 설정 → Navide 플러그인 목록에는 차단된 상태로 계속 표시돼요.',
    disabledDetail: '다시 켤 수 없어요. ‘제거’를 누르면 삭제돼요.',
    warnButtons: ['계속 사용', '사용 안 함', '제거'],
    disabledButtons: ['확인', '제거'],
  },
  'de-DE': {
    title: 'Navide-Plug-in blockiert',
    testBuildTitle: 'Test-Build zurückgezogen',
    warned: (plugin) => `Das Navide-Plug-in ${plugin}, das Sie aus einer Datei installiert haben, steht auf der Sperrliste von Navide.`,
    testBuildWarned: (plugin) => `Der von Ihnen installierte Test-Build des Navide-Plug-ins ${plugin} wurde zurückgezogen.`,
    disabled: (plugin) => `Navide hat das Navide-Plug-in ${plugin} deaktiviert, das Sie aus einer Datei installiert haben.`,
    reasons: {
      security: () => 'Navide hat diese Datei aus Sicherheitsgründen entfernt.',
      admin: () => 'Navide hat diese Datei entfernt.',
      'qualification-revoked': (publisher) => `Navide hat die Entwicklerqualifikation des Herausgebers ${publisher} widerrufen.`,
      'developer-withdrawn': () => 'Der Entwickler hat diese Datei zurückgezogen.',
      'testplace-withdrawn': () => 'Der Entwickler oder Navide hat diesen Testplace-Build zurückgezogen.',
      none: () => 'Navide hat diese Datei ohne Angabe eines Grundes auf die Sperrliste gesetzt.',
    },
    warnedDetail: 'Es läuft weiterhin. Sie können es weiter verwenden, deaktivieren oder entfernen. Unter Einstellungen → Navide-Plug-ins bleibt angezeigt, dass es blockiert ist.',
    disabledDetail: 'Es kann nicht wieder aktiviert werden. Mit „Entfernen“ löschen Sie es.',
    warnButtons: ['Weiter verwenden', 'Deaktivieren', 'Entfernen'],
    disabledButtons: ['OK', 'Entfernen'],
  },
  'fr-FR': {
    title: 'Plugin Navide bloqué',
    testBuildTitle: 'Version de test retirée',
    warned: (plugin) => `Le plugin Navide ${plugin}, que vous avez installé depuis un fichier, figure dans la liste de blocage de Navide.`,
    testBuildWarned: (plugin) => `La version de test du plugin Navide ${plugin} que vous avez installée a été retirée.`,
    disabled: (plugin) => `Navide a désactivé le plugin Navide ${plugin}, que vous avez installé depuis un fichier.`,
    reasons: {
      security: () => 'Navide a retiré ce fichier pour une raison de sécurité.',
      admin: () => 'Navide a retiré ce fichier.',
      'qualification-revoked': (publisher) => `Navide a révoqué la qualification de développeur de l’éditeur ${publisher}.`,
      'developer-withdrawn': () => 'Son développeur a retiré ce fichier.',
      'testplace-withdrawn': () => 'Son développeur ou Navide a retiré cette version de test Testplace.',
      none: () => 'Navide a ajouté ce fichier à sa liste de blocage sans indiquer de raison.',
    },
    warnedDetail: 'Il fonctionne encore. Vous pouvez continuer à l’utiliser, le désactiver ou le retirer ; Paramètres → Plugins Navide continue d’indiquer qu’il est bloqué.',
    disabledDetail: 'Il ne peut plus être activé. Choisissez « Retirer » pour le supprimer.',
    warnButtons: ['Continuer à l’utiliser', 'Désactiver', 'Retirer'],
    disabledButtons: ['OK', 'Retirer'],
  },
  'es-ES': {
    title: 'Complemento de Navide bloqueado',
    testBuildTitle: 'Compilación de prueba retirada',
    warned: (plugin) => `El complemento de Navide ${plugin}, que instalaste desde un archivo, está en la lista de bloqueo de Navide.`,
    testBuildWarned: (plugin) => `Se ha retirado la compilación de prueba del complemento de Navide ${plugin} que instalaste.`,
    disabled: (plugin) => `Navide ha desactivado el complemento de Navide ${plugin}, que instalaste desde un archivo.`,
    reasons: {
      security: () => 'Navide ha retirado este archivo por un motivo de seguridad.',
      admin: () => 'Navide ha retirado este archivo.',
      'qualification-revoked': (publisher) => `Navide ha revocado la cualificación de desarrollador del editor ${publisher}.`,
      'developer-withdrawn': () => 'Su desarrollador ha retirado este archivo.',
      'testplace-withdrawn': () => 'Su desarrollador o Navide ha retirado esta compilación de Testplace.',
      none: () => 'Navide ha añadido este archivo a su lista de bloqueo sin indicar el motivo.',
    },
    warnedDetail: 'Todavía funciona. Puedes seguir usándolo, desactivarlo o quitarlo; en Ajustes → Complementos de Navide seguirá apareciendo como bloqueado.',
    disabledDetail: 'No se puede volver a activar. Elige «Quitar» para eliminarlo.',
    warnButtons: ['Seguir usándolo', 'Desactivar', 'Quitar'],
    disabledButtons: ['Aceptar', 'Quitar'],
  },
  'pt-BR': {
    title: 'Plug-in do Navide bloqueado',
    testBuildTitle: 'Build de teste retirado',
    warned: (plugin) => `O plug-in do Navide ${plugin}, que você instalou de um arquivo, está na lista de bloqueio do Navide.`,
    testBuildWarned: (plugin) => `O build de teste do plug-in do Navide ${plugin} que você instalou foi retirado.`,
    disabled: (plugin) => `O Navide desativou o plug-in do Navide ${plugin}, que você instalou de um arquivo.`,
    reasons: {
      security: () => 'O Navide removeu este arquivo por um motivo de segurança.',
      admin: () => 'O Navide removeu este arquivo.',
      'qualification-revoked': (publisher) => `O Navide revogou a qualificação de desenvolvedor do editor ${publisher}.`,
      'developer-withdrawn': () => 'O desenvolvedor retirou este arquivo.',
      'testplace-withdrawn': () => 'O desenvolvedor ou o Navide retirou este build do Testplace.',
      none: () => 'O Navide colocou este arquivo na lista de bloqueio sem informar o motivo.',
    },
    warnedDetail: 'Ele ainda funciona. Você pode continuar usando, desativar ou remover; Configurações → Plug-ins do Navide continua mostrando que ele está bloqueado.',
    disabledDetail: 'Ele não pode mais ser ativado. Escolha “Remover” para excluí-lo.',
    warnButtons: ['Continuar usando', 'Desativar', 'Remover'],
    disabledButtons: ['OK', 'Remover'],
  },
  'ru-RU': {
    title: 'Плагин Navide заблокирован',
    testBuildTitle: 'Тестовая сборка отозвана',
    warned: (plugin) => `Плагин Navide ${plugin}, который вы установили из файла, находится в списке блокировки Navide.`,
    testBuildWarned: (plugin) => `Установленная вами тестовая сборка плагина Navide ${plugin} отозвана.`,
    disabled: (plugin) => `Navide отключил плагин Navide ${plugin}, который вы установили из файла.`,
    reasons: {
      security: () => 'Navide удалил этот файл по соображениям безопасности.',
      admin: () => 'Navide удалил этот файл.',
      'qualification-revoked': (publisher) => `Navide отозвал квалификацию разработчика у издателя ${publisher}.`,
      'developer-withdrawn': () => 'Разработчик отозвал этот файл.',
      'testplace-withdrawn': () => 'Разработчик или Navide отозвал эту сборку Testplace.',
      none: () => 'Navide внёс этот файл в список блокировки, не указав причину.',
    },
    warnedDetail: 'Он пока работает. Вы можете продолжить использовать его, отключить или удалить; в разделе Настройки → Плагины Navide по-прежнему будет показано, что он заблокирован.',
    disabledDetail: 'Включить его снова нельзя. Чтобы удалить его, выберите «Удалить».',
    warnButtons: ['Продолжить использовать', 'Отключить', 'Удалить'],
    disabledButtons: ['ОК', 'Удалить'],
  },
  'vi-VN': {
    title: 'Plugin Navide bị chặn',
    testBuildTitle: 'Bản thử nghiệm đã bị rút lại',
    warned: (plugin) => `Plugin Navide ${plugin} mà bạn cài từ tệp nằm trong danh sách chặn của Navide.`,
    testBuildWarned: (plugin) => `Bản thử nghiệm của plugin Navide ${plugin} mà bạn đã cài đã bị rút lại.`,
    disabled: (plugin) => `Navide đã tắt plugin Navide ${plugin} mà bạn cài từ tệp.`,
    reasons: {
      security: () => 'Navide đã gỡ xuống tệp này vì lý do bảo mật.',
      admin: () => 'Navide đã gỡ xuống tệp này.',
      'qualification-revoked': (publisher) => `Navide đã thu hồi tư cách nhà phát triển của nhà phát hành ${publisher}.`,
      'developer-withdrawn': () => 'Nhà phát triển đã rút lại tệp này.',
      'testplace-withdrawn': () => 'Nhà phát triển hoặc Navide đã rút lại bản Testplace này.',
      none: () => 'Navide đã đưa tệp này vào danh sách chặn mà không nêu lý do.',
    },
    warnedDetail: 'Plugin vẫn đang chạy. Bạn có thể tiếp tục dùng, tắt hoặc gỡ; Cài đặt → Plugin Navide vẫn hiển thị là plugin bị chặn.',
    disabledDetail: 'Không thể bật lại plugin này. Chọn “Gỡ” để xóa.',
    warnButtons: ['Tiếp tục dùng', 'Tắt', 'Gỡ'],
    disabledButtons: ['OK', 'Gỡ'],
  },
}

/** The one-time dialog for a block, in the user's language; `choices[i]` is
 * what button `i` means. Button 0 changes nothing, so dismissing is safe. */
export function digestBlockDialogText(
  prompt: DigestBlockPrompt,
  locale: SupportedLocale,
): { title: string; message: string; detail: string; buttons: string[]; choices: DigestBlockChoice[] } {
  const strings = hostStrings(STRINGS, locale)
  const plugin = `${revealUnsafeLineText(prompt.pluginId)} ${revealUnsafeLineText(prompt.version)}`
  const reasonLine = strings.reasons[prompt.reason ?? 'none'](revealUnsafeLineText(prompt.pluginId.split('.')[0]))
  if (prompt.action === 'disable') {
    return {
      title: strings.title,
      message: strings.disabled(plugin),
      detail: `${reasonLine}\n\n${strings.disabledDetail}`,
      buttons: [...strings.disabledButtons],
      choices: ['keep', 'remove'],
    }
  }
  return {
    title: prompt.testBuild ? strings.testBuildTitle : strings.title,
    message: prompt.testBuild ? strings.testBuildWarned(plugin) : strings.warned(plugin),
    detail: `${reasonLine}\n\n${strings.warnedDetail}`,
    buttons: [...strings.warnButtons],
    choices: ['keep', 'disable', 'remove'],
  }
}
