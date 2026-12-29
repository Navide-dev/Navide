// Reusable "What's New" announcements.
//
// When the app starts running a version that has an entry here — and the user
// hasn't seen that version's announcement yet — App.vue shows WhatsNewModal
// once. To announce a future release (a rename, a headline feature, a migration
// note, …), just add an entry: the modal machinery handles showing it a single
// time, keyed on the app version. Prepend a NEW entry — retitling the one on
// top loses the release it belonged to (v0.1.78 was lost that way), which the
// no-gaps test in whatsNew.test.ts now catches.
//
// An entry may also carry a guided tour (`tour`): steps that point at the UI
// the release added, offered as "Take the tour" wherever the announcement
// appears. How to write one: docs/en-US/release-announcements.md.
//
// Content lives here (not in the i18n JSON) so an announcement is one self
// contained edit. Each field carries zh-TW and en-US, and may carry ja-JP or
// any later UI language; pickText falls back to en-US for a later language
// and to the default locale (zh-TW) for anything else missing.

import { isBetaUiLocale } from '@navide/plugin-ui/foundation'
import type { TourStep } from './tours'

export type WhatsNewText = {
  'zh-TW': string
  'en-US': string
  'ja-JP'?: string
  'zh-CN'?: string
  'ko-KR'?: string
  'es-ES'?: string
  'fr-FR'?: string
  'de-DE'?: string
  'pt-BR'?: string
  'ru-RU'?: string
  'vi-VN'?: string
}

/**
 * A headline feature given its own panel above the bullet list.
 *
 * Reserved for a release that introduces something a person did not have
 * before — not a better version of a thing they already used. A spotlight on
 * every release is a spotlight on nothing, so this stays empty unless the
 * release is also marked `major`.
 */
export interface WhatsNewSpotlight {
  /** Product name, shown as-is in both locales (e.g. 'Navide Cloud'). */
  name: string
  /** One line saying what it is, not what changed. */
  tagline: WhatsNewText
  /** What it lets somebody do. Three or four, each a capability. */
  points: WhatsNewText[]
}

export interface WhatsNewEntry {
  /** App version this announcement belongs to, e.g. '0.1.65'. */
  version: string
  title: WhatsNewText
  /** Bullet highlights shown in order. */
  highlights: WhatsNewText[]
  /** Optional footer note, e.g. an action the user should take. */
  note?: WhatsNewText
  /**
   * Marks a release worth stopping for: the modal takes on celebratory chrome
   * and says so in words. Every release matters to whoever shipped it, so the
   * bar here is the user's, not ours — a new surface, or something that
   * changes how the app is used.
   */
  major?: boolean
  /** The one feature this release is remembered for. Requires `major`. */
  spotlight?: WhatsNewSpotlight
  /**
   * Headline features drawn as side-by-side cards above the bullet list — for
   * a release with more than one thing worth stopping for, where a single
   * spotlight would have to pick one.
   */
  features?: WhatsNewFeature[]
  /**
   * A guided tour of this release (engine: lib/tours.ts, GuidedTour.vue).
   * When present, the post-update popup, Help → What's New… and the
   * announcement centre all offer "Take the tour". Step text is i18n keys under
   * tourI18nNamespace(version), e.g. `tour.v0_2_10.*`.
   */
  tour?: TourStep[]
  /**
   * The release's videos on YouTube, exported to whats-new.json for the
   * website's /news page (not shown in the app). Add them only once the
   * videos are public: a release ships before its videos do, so they are
   * added afterwards and published with a `whats_new_only` mirror run
   * (docs/en-US/release-announcements.md).
   */
  videos?: WhatsNewVideo[]
}

/** A release video: https://youtu.be/… or https://youtube.com/… only. */
export interface WhatsNewVideo {
  url: string
  /** `landscape` is the 16:9 release video, `shorts` the 9:16 Short. */
  kind: 'landscape' | 'shorts'
}

/** One headline-feature card in the What's New modal. */
export interface WhatsNewFeature {
  /** A single glyph drawn in the card's badge. */
  icon: string
  name: WhatsNewText
  /** One or two lines saying what it lets somebody do. */
  tagline: WhatsNewText
  /** Where to find it, e.g. "Settings → Channels". */
  where: WhatsNewText
}

// Chrome labels (header + dismiss button), kept here so the whole announcement
// is editable in one place without touching the i18n JSON.
export const WHATS_NEW_CHROME = {
  header: { 'zh-TW': '新版更新', 'en-US': 'What’s New', 'ja-JP': '新機能' } as WhatsNewText,
  dismiss: { 'zh-TW': '知道了', 'en-US': 'Got It', 'ja-JP': 'OK' } as WhatsNewText,
  /** Replaces `header` on a release marked `major`. */
  majorHeader: { 'zh-TW': '重大更新', 'en-US': 'Major Update', 'ja-JP': 'メジャーアップデート' } as WhatsNewText,
  /** Heading over the bullet list once a spotlight sits above it. */
  alsoIn: { 'zh-TW': '這一版還有', 'en-US': 'Also in this release', 'ja-JP': 'このリリースのその他の変更' } as WhatsNewText,
  /** Label above the spotlight panel. */
  introducing: { 'zh-TW': '隆重介紹', 'en-US': 'Introducing', 'ja-JP': '新登場' } as WhatsNewText,
  /** Heading over the bullet list once feature cards sit above it. */
  details: { 'zh-TW': '細節', 'en-US': 'The details', 'ja-JP': '詳細' } as WhatsNewText,
  /** Buttons on an entry that carries a tour. */
  takeTour: { 'zh-TW': '帶我看一遍', 'en-US': 'Take the Tour', 'ja-JP': 'ツアーを見る' } as WhatsNewText,
  retakeTour: { 'zh-TW': '再看一次導覽', 'en-US': 'Replay the Tour', 'ja-JP': 'ツアーをもう一度' } as WhatsNewText,
  notNow: { 'zh-TW': '先不用', 'en-US': 'Not Now', 'ja-JP': '今はしない' } as WhatsNewText,
  /** Footer hint beside the buttons: where "Not now" leaves the way back. */
  reopenHint: {
    'zh-TW': '之後可從選單列「輔助說明（Help）→ 新版更新…」再打開',
    'en-US': 'Reopen it any time from Help → What’s New…',
    'ja-JP': '「ヘルプ → 新機能…」からいつでも開けます',
  } as WhatsNewText,
}

export const WHATS_NEW: WhatsNewEntry[] = [
  {
    version: '0.2.60',
    title: {
      'zh-TW': '換帳號後，分格會接著做',
      'en-US': 'Panes Carry On After an Account Switch',
      'ja-JP': 'アカウントを切り替えても、ペインは作業を続けます',
      'zh-CN': '换账号后，分格会接着做',
      'ko-KR': '계정을 전환해도 pane이 작업을 이어갑니다',
      'es-ES': 'Los panes siguen trabajando tras cambiar de cuenta',
      'fr-FR': 'Les panes poursuivent leur travail après un changement de compte',
      'de-DE': 'Bereiche arbeiten nach einem Kontowechsel weiter',
      'pt-BR': 'Os panes continuam o trabalho após a troca de conta',
      'ru-RU': 'После смены аккаунта панели продолжают работу',
      'vi-VN': 'Các pane làm tiếp sau khi chuyển tài khoản',
    },
    highlights: [
      {
        'zh-TW': '更新後請先看一下：如果你在 Navide 加過 Claude 的 API 金鑰，請到「設定 → 帳號」看那把金鑰。若寫著「新分格使用中」而你不想用，請按「新分格不再使用」。用金鑰的 Claude 終端機分格，標題列會標示「API 金鑰」。如果有分格這樣標示，請滑到任一個 Claude 分格的帳號標籤，按「全部改為跟隨」：用金鑰的分格會重開一次、接續對話，改用你的訂閱帳號。你自己固定在其他帳號的分格也會一起改。正在執行的分格會先問你。更新後還沒打開過的分格不會換，打開後若標示「API 金鑰」，請再按一次。如果使用中的帳號本身就是 API 金鑰，請改在有開「跟隨帳號切換」的 Claude 分格，從它的帳號清單選一個已登入的帳號。留在金鑰上的分格會繼續依用量計費。',
        'en-US': 'Check this first after updating: if you have added a Claude API key in Navide, open Settings → Accounts and look at that key. If it says “New panes use this” and you do not want to use it, press “Stop using for new panes”. Claude terminal panes that use a key show “API key” in the title bar. If any pane shows it, move the pointer over the account label on a Claude pane and press “Make All Follow”: the panes on the key reopen once, continue their conversations and use your subscription account. Panes you fixed to another account yourself are changed too. A pane that is working is asked about first. A pane you have not opened since the update is not moved, so open it and press the button again if it shows “API key”. If your active account is an API key itself, go to a Claude pane with “Follow account switch” turned on and choose a signed-in account in its account list instead. Any pane left on the key is still billed by usage.',
        'ja-JP': '更新後に最初にご確認ください：Navide に Claude の API キーを追加したことがある場合は、「設定 → アカウント」でそのキーを確認してください。「新しいペインで使用中」と表示されていて、使いたくないときは、「新しいペインでの使用をやめる」を押してください。API キーを使っている Claude のターミナルペインは、タイトルバーに「API キー」と表示されます。表示されているペインがあれば、いずれかの Claude ペインのアカウントラベルにマウスを合わせて「すべて追従にする」を押してください。キーを使っているペインは一度開き直されて会話を続け、サブスクリプションアカウントを使います。自分で別のアカウントに固定したペインも一緒に変わります。実行中のペインは先に確認します。更新後にまだ開いていないペインは切り替わりません。開いて「API キー」と表示されたら、もう一度ボタンを押してください。使用中のアカウント自体が API キーの場合は、代わりに「アカウント切り替えに追従」がオンの Claude ペインで、そのアカウント一覧からログイン済みのアカウントを選んでください。キーを使ったままのペインは、引き続き使用量に応じて課金されます。',
        'zh-CN': '更新后请先看一下：如果你在 Navide 加过 Claude 的 API 密钥，请到“设置 → 账号”看那个密钥。若写着“新分格正在使用”而你不想用，请按“新分格不再使用”。用密钥的 Claude 终端分格，标题栏会标示“API 密钥”。如果有分格这样标示，请把鼠标移到任一个 Claude 分格的账号标签上，按“全部改为跟随”：用密钥的分格会重开一次、接续对话，改用你的订阅账号。你自己固定在其他账号的分格也会一起改。正在运行的分格会先问你。更新后还没打开过的分格不会换，打开后若标示“API 密钥”，请再按一次。如果使用中的账号本身就是 API 密钥，请改在已打开“跟随账号切换”的 Claude 分格，从它的账号列表选一个已登录的账号。留在密钥上的分格会继续按用量计费。',
        'ko-KR': '업데이트 후 먼저 확인하세요: Navide에 Claude API 키를 추가한 적이 있다면 ‘설정 → 계정’에서 그 키를 확인하세요. ‘새 패널에서 사용 중’이라고 표시되어 있고 사용하고 싶지 않다면 ‘새 패널에서 사용 중지’를 누르세요. 키를 쓰는 Claude 터미널 pane은 제목 표시줄에 ‘API 키’가 표시됩니다. 그렇게 표시된 pane이 있으면 아무 Claude pane의 계정 라벨에 마우스를 올리고 ‘모두 따라가게 하기’를 누르세요. 키를 쓰는 pane이 한 번 다시 열려 대화를 이어 가고 구독 계정을 사용합니다. 직접 다른 계정에 고정한 pane도 함께 바뀝니다. 작업 중인 pane은 먼저 확인을 받습니다. 업데이트 후 아직 열지 않은 pane은 바뀌지 않으니, 열었을 때 ‘API 키’가 표시되면 버튼을 다시 누르세요. 사용 중인 계정 자체가 API 키라면, 대신 ‘계정 전환 따라가기’가 켜져 있는 Claude pane의 계정 목록에서 로그인된 계정을 고르세요. 키에 남아 있는 pane은 계속 사용량에 따라 요금이 청구됩니다.',
        'es-ES': 'Comprueba esto primero después de actualizar: si has añadido una clave de API de Claude en Navide, abre Ajustes → Cuentas y mira esa clave. Si pone «En uso en paneles nuevos» y no quieres usarla, pulsa «Dejar de usar en paneles nuevos». Los panes de terminal de Claude que usan una clave muestran «Clave de API» en la barra de título. Si alguno la muestra, pasa el ratón por la etiqueta de la cuenta de un pane de Claude y pulsa «Hacer que todos sigan»: los panes que usan la clave se vuelven a abrir una vez, continúan su conversación y usan tu cuenta de suscripción. También cambian los panes que tú hayas fijado a otra cuenta. Si un pane está trabajando, se te pregunta antes. Un pane que no hayas abierto desde la actualización no cambia: ábrelo y, si muestra «Clave de API», pulsa el botón otra vez. Si tu cuenta activa es una clave de API, ve en su lugar a un pane de Claude con «Seguir el cambio de cuenta» activado y elige en su lista de cuentas una cuenta con la sesión iniciada. Los panes que sigan con la clave se seguirán cobrando según el uso.',
        'fr-FR': 'À vérifier en premier après la mise à jour : si vous avez ajouté une clé API Claude dans Navide, ouvrez Paramètres → Comptes et regardez cette clé. Si elle indique « Utilisé par les nouveaux panneaux » et que vous ne voulez pas l’utiliser, appuyez sur « Ne plus utiliser pour les nouveaux panneaux ». Les panes de terminal Claude qui utilisent une clé affichent « Clé API » dans la barre de titre. Si un pane l’affiche, survolez l’étiquette du compte d’un pane Claude et appuyez sur « Faire tout suivre » : les panes qui utilisent la clé sont rouverts une fois, poursuivent leur conversation et utilisent votre compte d’abonnement. Les panes que vous avez vous-même fixés à un autre compte changent aussi. Pour un pane en plein travail, une confirmation est d’abord demandée. Un pane que vous n’avez pas ouvert depuis la mise à jour ne change pas : ouvrez-le et, s’il affiche « Clé API », appuyez de nouveau sur le bouton. Si votre compte actif est lui-même une clé API, allez plutôt dans un pane Claude où « Suivre le changement de compte » est activé et choisissez un compte connecté dans sa liste des comptes. Les panes restés sur la clé sont toujours facturés à l’usage.',
        'de-DE': 'Bitte nach dem Update zuerst prüfen: Wenn du in Navide einen Claude-API-Schlüssel hinzugefügt hast, öffne Einstellungen → Konten und sieh dir diesen Schlüssel an. Steht dort „Für neue Bereiche aktiv“ und du möchtest ihn nicht verwenden, klicke auf „Nicht mehr für neue Bereiche verwenden“. Claude-Terminalbereiche, die einen Schlüssel verwenden, zeigen in der Titelleiste „API-Schlüssel“ an. Ist das bei einem Bereich der Fall, bewege den Mauszeiger auf das Kontolabel eines Claude-Bereichs und klicke auf „Alle folgen lassen“: Die Bereiche mit dem Schlüssel werden einmal neu geöffnet, setzen ihre Unterhaltung fort und verwenden dein Abo-Konto. Bereiche, die du selbst auf ein anderes Konto festgelegt hast, werden ebenfalls umgestellt. Bei einem Bereich, der gerade arbeitet, wird zuerst nachgefragt. Ein Bereich, den du seit dem Update noch nicht geöffnet hast, wird nicht umgestellt: Öffne ihn und klicke noch einmal auf die Schaltfläche, wenn er „API-Schlüssel“ anzeigt. Ist dein aktives Konto selbst ein API-Schlüssel, geh stattdessen zu einem Claude-Bereich, bei dem „Kontowechsel folgen“ eingeschaltet ist, und wähle in seiner Kontoliste ein angemeldetes Konto. Bereiche, die beim Schlüssel bleiben, werden weiter nach Verbrauch abgerechnet.',
        'pt-BR': 'Confira isto primeiro depois de atualizar: se você adicionou uma chave de API do Claude no Navide, abra Configurações → Contas e veja essa chave. Se estiver escrito “Em uso em novos painéis” e você não quiser usá-la, clique em “Parar de usar em novos painéis”. Os panes de terminal do Claude que usam uma chave mostram “Chave de API” na barra de título. Se algum pane mostrar isso, passe o mouse sobre o rótulo da conta de um pane do Claude e clique em “Fazer todos acompanharem”: os panes que usam a chave são reabertos uma vez, continuam a conversa e usam sua conta de assinatura. Os panes que você mesmo fixou em outra conta também mudam. Se um pane estiver trabalhando, você é consultado antes. Um pane que você ainda não abriu desde a atualização não muda: abra-o e, se mostrar “Chave de API”, clique no botão de novo. Se a sua conta ativa for uma chave de API, vá em vez disso a um pane do Claude com “Acompanhar a troca de conta” ativado e escolha uma conta conectada na lista de contas dele. Os panes que ficarem na chave continuam sendo cobrados por uso.',
        'ru-RU': 'Проверьте это сразу после обновления: если вы добавляли в Navide API-ключ Claude, откройте «Настройки → Аккаунты» и посмотрите на этот ключ. Если там написано «Используется в новых панелях», а вы не хотите его использовать, нажмите «Не использовать в новых панелях». У терминальных панелей Claude, работающих на ключе, в заголовке указано «API-ключ». Если такая панель есть, наведите указатель на метку аккаунта любой панели Claude и нажмите «Сделать все следующими»: панели на ключе откроются заново один раз, продолжат свой разговор и будут использовать ваш аккаунт с подпиской. Панели, которые вы сами закрепили за другим аккаунтом, тоже изменятся. О работающей панели сначала будет задан вопрос. Панель, которую вы ещё не открывали после обновления, не переключится: откройте её и, если в заголовке указано «API-ключ», нажмите кнопку ещё раз. Если активный аккаунт сам является API-ключом, вместо этого перейдите в панель Claude, где включено «Следовать за переключением аккаунта», и выберите в её списке аккаунтов аккаунт с выполненным входом. Панели, оставшиеся на ключе, по-прежнему будут оплачиваться по расходу.',
        'vi-VN': 'Hãy xem mục này trước sau khi cập nhật: nếu bạn đã thêm khóa API của Claude trong Navide, hãy mở Cài đặt → Tài khoản và xem khóa đó. Nếu khóa ghi “Đang dùng cho khung mới” mà bạn không muốn dùng, hãy nhấn “Ngừng dùng cho khung mới”. Các pane terminal Claude dùng khóa sẽ hiện “Khóa API” trên thanh tiêu đề. Nếu có pane hiện như vậy, hãy đưa chuột lên nhãn tài khoản của một pane Claude bất kỳ và nhấn “Cho tất cả đi theo”: các pane đang dùng khóa sẽ mở lại một lần, tiếp tục cuộc hội thoại và dùng tài khoản thuê bao của bạn. Các pane bạn đã tự cố định vào tài khoản khác cũng được đổi theo. Pane đang làm việc sẽ được hỏi trước. Pane bạn chưa mở từ khi cập nhật sẽ không được đổi; hãy mở pane đó và nếu hiện “Khóa API” thì nhấn nút lần nữa. Nếu chính tài khoản đang dùng là khóa API, thay vào đó hãy vào một pane Claude đang bật “Đi theo khi chuyển tài khoản” và chọn một tài khoản đã đăng nhập trong danh sách tài khoản của pane đó. Pane nào vẫn dùng khóa sẽ tiếp tục bị tính phí theo mức sử dụng.',
      },
      {
        'zh-TW': '重開 App 或自動重開 Claude 分格時，會先用你使用中的訂閱帳號，不再直接用設成「用於新分格」的 API 金鑰。你自己按「重建」的分格和接回的舊對話，也不再換到那把金鑰；原本就在用金鑰的分格照舊。全新的分格：你自己把金鑰設成「用於新分格」時會用那把金鑰，開分格時另外選了已登入的帳號則用那個帳號；由自動切換設成的，只在訂閱帳號全部用完時才用。如果你的 Claude 帳號只有 API 金鑰，重開的分格仍會用金鑰。訂閱帳號全部用完時，有打開「額度用完時可自動切到這個帳號」的金鑰仍會自動使用，依用量計費。',
        'en-US': 'When you reopen the app, or a Claude pane is reopened automatically, it first uses the subscription account you are using, and no longer goes straight to the API key set to “Use for new panes”. Panes you rebuild yourself and old conversations you resume no longer switch to that key either; a pane already on the key stays on it. A brand-new pane uses the key when you set it to “Use for new panes” yourself, unless you choose a signed-in account for that pane. If automatic switching set it, new panes use it only while every subscription account is used up. If API keys are the only Claude accounts you have, reopened panes still use the key. When every subscription account is used up, a key with “Switch to this account automatically when quota runs out” turned on is still used automatically and is billed by usage.',
        'ja-JP': 'アプリを開き直したとき、または Claude のペインが自動で開き直されたときは、まず使用中のサブスクリプションアカウントを使います。「新しいペインで使う」に設定した API キーをすぐに使うことはなくなりました。自分で「再構築」を押したペインや再開した以前の会話も、そのキーには切り替わりません。すでにキーを使っているペインはそのままです。まったく新しいペインは、自分でキーを「新しいペインで使う」に設定した場合はそのキーを使い、開くときにログイン済みの別のアカウントを選んだ場合はそのアカウントを使います。自動切り替えが設定した場合は、サブスクリプションアカウントをすべて使い切っている間だけキーを使います。Claude のアカウントが API キーだけの場合は、開き直したペインも引き続きキーを使います。サブスクリプションアカウントをすべて使い切ったときは、「クォータを使い切ったらこのアカウントへ自動で切り替える」をオンにしたキーが引き続き自動で使われ、使用量に応じて課金されます。',
        'zh-CN': '重开 App 或自动重开 Claude 分格时，会先用你使用中的订阅账号，不再直接用设为“用于新分格”的 API 密钥。你自己按“重建”的分格和接回的旧对话，也不再换到那个密钥；原本就在用密钥的分格照旧。全新的分格：你自己把密钥设为“用于新分格”时会用那个密钥，开分格时另外选了已登录的账号则用那个账号；由自动切换设的，只在订阅账号全部用完时才用。如果你的 Claude 账号只有 API 密钥，重开的分格仍会用密钥。订阅账号全部用完时，打开了“额度用完时可自动切换到此账号”的密钥仍会自动使用，按用量计费。',
        'ko-KR': '앱을 다시 열거나 Claude pane이 자동으로 다시 열릴 때는 사용 중인 구독 계정을 먼저 사용하며, ‘새 패널에 사용’으로 설정한 API 키를 바로 쓰지 않습니다. 직접 ‘다시 빌드’를 누른 pane과 다시 이어서 연 이전 대화도 더 이상 그 키로 바뀌지 않으며, 이미 키를 쓰던 pane은 그대로입니다. 완전히 새로운 pane은 직접 키를 ‘새 패널에 사용’으로 설정했을 때 그 키를 사용하고, 열 때 로그인된 다른 계정을 고르면 그 계정을 사용합니다. 자동 전환이 설정한 경우에는 구독 계정을 모두 소진한 동안에만 키를 사용합니다. Claude 계정이 API 키뿐이라면 다시 연 pane도 계속 키를 사용합니다. 구독 계정을 모두 소진하면 ‘할당량이 소진되면 이 계정으로 자동 전환’을 켜 둔 키는 여전히 자동으로 사용되며, 사용량에 따라 요금이 청구됩니다.',
        'es-ES': 'Al volver a abrir la app, o cuando un pane de Claude se reabre solo, se usa primero la cuenta de suscripción que tienes en uso, y ya no directamente la clave de API marcada como «Usar en paneles nuevos». Los panes que reconstruyes tú con «Reconstruir» y las conversaciones antiguas que retomas tampoco pasan ya a esa clave; un pane que ya usa la clave sigue con ella. Un pane totalmente nuevo usa la clave cuando tú mismo la has marcado como «Usar en paneles nuevos», salvo que elijas para él una cuenta con la sesión iniciada. Si la marcó el cambio automático, los panes nuevos solo la usan mientras todas las cuentas de suscripción estén agotadas. Si tus únicas cuentas de Claude son claves de API, los panes que se reabren siguen usando la clave. Cuando se agotan todas las cuentas de suscripción, una clave con «Cambiar a esta cuenta automáticamente cuando se agote la cuota» activado se sigue usando automáticamente y se cobra según el uso.',
        'fr-FR': 'Quand vous rouvrez l’application, ou quand un pane Claude est rouvert automatiquement, le compte d’abonnement que vous utilisez passe en premier ; la clé API réglée sur « Utiliser pour les nouveaux panneaux » n’est plus utilisée directement. Les panes que vous reconstruisez avec « Reconstruire » et les anciennes conversations que vous reprenez ne passent plus non plus sur cette clé ; un pane qui l’utilise déjà la garde. Un pane entièrement nouveau utilise la clé quand vous l’avez vous-même réglée sur « Utiliser pour les nouveaux panneaux », sauf si vous choisissez pour lui un compte connecté. Si c’est le basculement automatique qui l’a réglée, les nouveaux panes ne l’utilisent que tant que tous les comptes d’abonnement sont épuisés. Si vos seuls comptes Claude sont des clés API, les panes rouverts utilisent toujours la clé. Quand tous les comptes d’abonnement sont épuisés, une clé pour laquelle « Basculer automatiquement vers ce compte quand le quota est épuisé » est activé reste utilisée automatiquement et est facturée à l’usage.',
        'de-DE': 'Wenn du die App neu öffnest oder ein Claude-Bereich automatisch neu geöffnet wird, wird zuerst das Abo-Konto verwendet, das du gerade nutzt, und nicht mehr direkt der API-Schlüssel mit „Für neue Bereiche verwenden“. Auch Bereiche, die du selbst mit „Neu aufbauen“ neu aufbaust, und alte Unterhaltungen, die du fortsetzt, wechseln nicht mehr zu diesem Schlüssel; ein Bereich, der ihn schon verwendet, bleibt dabei. Ein ganz neuer Bereich verwendet den Schlüssel, wenn du ihn selbst auf „Für neue Bereiche verwenden“ gesetzt hast, außer du wählst für den Bereich ein angemeldetes Konto. Hat der automatische Wechsel ihn gesetzt, verwenden neue Bereiche ihn nur, solange alle Abo-Konten aufgebraucht sind. Sind API-Schlüssel deine einzigen Claude-Konten, verwenden neu geöffnete Bereiche weiterhin den Schlüssel. Sind alle Abo-Konten aufgebraucht, wird ein Schlüssel, bei dem „Bei aufgebrauchtem Kontingent automatisch zu diesem Konto wechseln“ eingeschaltet ist, weiterhin automatisch verwendet und nach Verbrauch abgerechnet.',
        'pt-BR': 'Ao reabrir o app, ou quando um pane do Claude é reaberto automaticamente, a conta de assinatura em uso vem primeiro, e a chave de API marcada como “Usar em novos painéis” não é mais usada diretamente. Os panes que você mesmo reconstrói com “Reconstruir” e as conversas antigas que você retoma também não passam mais para essa chave; um pane que já usa a chave continua com ela. Um pane totalmente novo usa a chave quando você mesmo a marcou como “Usar em novos painéis”, a menos que escolha para ele uma conta conectada. Se foi a troca automática que a marcou, os panes novos só a usam enquanto todas as contas de assinatura estiverem esgotadas. Se suas únicas contas do Claude forem chaves de API, os panes reabertos continuam usando a chave. Quando todas as contas de assinatura se esgotam, uma chave com “Mudar para esta conta automaticamente quando a cota acabar” ligada continua sendo usada automaticamente e é cobrada por uso.',
        'ru-RU': 'Когда вы снова открываете приложение или панель Claude переоткрывается автоматически, сначала используется аккаунт с подпиской, которым вы пользуетесь, а не сразу API-ключ с отметкой «Использовать в новых панелях». Панели, которые вы сами пересобираете кнопкой «Пересобрать», и старые разговоры, которые вы возобновляете, тоже больше не переходят на этот ключ; панель, которая уже работает на ключе, остаётся на нём. Совсем новая панель использует ключ, если вы сами отметили его «Использовать в новых панелях», кроме случая, когда вы выбираете для неё аккаунт с выполненным входом. Если его отметило автоматическое переключение, новые панели используют ключ только пока исчерпаны все аккаунты с подпиской. Если у вас из аккаунтов Claude есть только API-ключи, переоткрытые панели по-прежнему используют ключ. Когда все аккаунты с подпиской исчерпаны, ключ с включённым параметром «Автоматически переключаться на этот аккаунт, когда квота исчерпана» по-прежнему используется автоматически и оплачивается по расходу.',
        'vi-VN': 'Khi bạn mở lại ứng dụng, hoặc khi pane Claude được tự động mở lại, tài khoản thuê bao bạn đang dùng sẽ được dùng trước, không còn dùng ngay khóa API đặt là “Dùng cho khung mới”. Các pane bạn tự nhấn “Dựng lại” và các cuộc trò chuyện cũ bạn mở tiếp cũng không còn chuyển sang khóa đó; pane đang dùng khóa thì vẫn giữ nguyên. Pane hoàn toàn mới dùng khóa khi chính bạn đặt khóa đó là “Dùng cho khung mới”, trừ khi bạn chọn cho pane một tài khoản đã đăng nhập. Nếu do tự động chuyển đặt, các pane mới chỉ dùng khóa khi mọi tài khoản thuê bao đều hết hạn mức. Nếu tài khoản Claude của bạn chỉ có khóa API, các pane mở lại vẫn dùng khóa. Khi mọi tài khoản thuê bao đều hết hạn mức, khóa đã bật “Tự động chuyển sang tài khoản này khi hết hạn mức” vẫn được tự động dùng và tính phí theo mức sử dụng.',
      },
      {
        'zh-TW': '額度用完自動換 Claude 帳號時，正在忙的分格會做完手上這一輪再換。標題列會標出「還沒換帳號」。真的被額度擋下的分格會馬上換，背景工作會停止。',
        'en-US': 'When a used-up quota switches your Claude account automatically, busy panes finish their current turn first and then switch. Their title bar says “Not switched yet”. A pane actually stopped by the quota switches right away, and its background work stops.',
        'ja-JP': 'クォータを使い切って Claude アカウントが自動で切り替わるとき、作業中のペインは今のターンを終えてから切り替わります。タイトルバーに「未切り替え」と表示されます。実際にクォータで止まったペインはすぐに切り替わり、バックグラウンドの作業は停止します。',
        'zh-CN': '额度用完自动换 Claude 账号时，正在忙的分格会做完手上这一轮再换。标题栏会标出“还没换账号”。真的被额度挡下的分格会马上换，后台工作会停止。',
        'ko-KR': '할당량이 소진되어 Claude 계정이 자동으로 전환될 때, 작업 중인 pane은 진행 중인 턴을 마친 뒤 전환합니다. 제목 표시줄에 ‘아직 전환 안 됨’이 표시됩니다. 실제로 할당량 때문에 멈춘 pane은 바로 전환되고, 백그라운드 작업은 중지됩니다.',
        'es-ES': 'Cuando se agota la cuota y la cuenta de Claude cambia sola, los panes ocupados terminan el turno en curso antes de cambiar. Su barra de título indica «Aún sin cambiar». Un pane realmente detenido por la cuota cambia de inmediato y su trabajo en segundo plano se detiene.',
        'fr-FR': 'Quand le quota est épuisé et que le compte Claude change automatiquement, les panes occupés terminent d’abord leur tour en cours. Leur barre de titre indique « Pas encore changé ». Un pane réellement arrêté par le quota change tout de suite, et son travail en arrière-plan s’arrête.',
        'de-DE': 'Wenn das Kontingent aufgebraucht ist und das Claude-Konto automatisch wechselt, beenden beschäftigte Bereiche erst ihren laufenden Zug. In ihrer Titelleiste steht „Noch nicht gewechselt“. Ein Bereich, den das Kontingent wirklich gestoppt hat, wechselt sofort, und seine Hintergrundarbeit wird beendet.',
        'pt-BR': 'Quando a cota acaba e a conta do Claude troca automaticamente, os panes ocupados terminam o turno atual antes de trocar. A barra de título mostra “Ainda não trocou”. Um pane realmente parado pela cota troca na hora, e o trabalho dele em segundo plano é interrompido.',
        'ru-RU': 'Когда квота исчерпана и аккаунт Claude меняется автоматически, занятые панели сначала завершают текущий ход. В строке заголовка видно «Ещё не переключено». Панель, которую действительно остановила квота, переключается сразу, а её фоновая работа останавливается.',
        'vi-VN': 'Khi hết hạn mức và tài khoản Claude tự động chuyển, các pane đang bận sẽ làm xong lượt hiện tại rồi mới chuyển. Thanh tiêu đề hiện “Chưa chuyển”. Pane thực sự bị hạn mức chặn lại sẽ chuyển ngay, và công việc chạy nền của nó sẽ dừng.',
      },
      {
        'zh-TW': '換成另一家 CLI 後，Navide 會把最近的工作整理成交接，等新的 CLI 準備好再送進去，排隊的訊息接著送。沒送進去或不確定有沒有送到時，會在切換的視窗或綁定的聊天室告訴你。新的 CLI 不會有原本的整段對話。',
        'en-US': 'After you change a pane to another CLI, Navide sums up the recent work as a handoff, sends it once the new CLI is ready, and then sends the queued messages. When the handoff was not sent, or it cannot tell whether it arrived, it tells you in the switch window or in the chat bound to the pane. The new CLI does not have the whole earlier conversation.',
        'ja-JP': 'ペインを別の CLI に替えると、Navide が最近の作業を引き継ぎとしてまとめ、新しい CLI の準備ができてから送り、続けて待機中のメッセージを送ります。送れなかったときや、届いたか確認できないときは、切り替えのウィンドウか、紐付けたチャットでお知らせします。新しい CLI に、元の会話全体は引き継がれません。',
        'zh-CN': '换成另一家 CLI 后，Navide 会把最近的工作整理成交接，等新的 CLI 准备好再送进去，排队的消息接着送。没送进去或不确定有没有送到时，会在切换的窗口或绑定的聊天室告诉你。新的 CLI 不会有原来的整段对话。',
        'ko-KR': 'pane을 다른 CLI로 바꾸면 Navide가 최근 작업을 인계 내용으로 정리해 새 CLI가 준비된 뒤 보내고, 이어서 대기 중인 메시지를 보냅니다. 보내지 못했거나 전달 여부를 확인할 수 없으면 전환 창이나 연결된 채팅에서 알려 줍니다. 새 CLI에는 이전 대화 전체가 이어지지 않습니다.',
        'es-ES': 'Al cambiar un pane a otra CLI, Navide resume el trabajo reciente en un traspaso, lo envía cuando la nueva CLI está lista y después envía los mensajes en cola. Si no se pudo enviar o no se sabe si llegó, te avisa en la ventana del cambio o en el chat vinculado. La nueva CLI no tiene toda la conversación anterior.',
        'fr-FR': 'Quand vous passez un pane à une autre CLI, Navide résume le travail récent, transmet ce résumé une fois la nouvelle CLI prête, puis envoie les messages en attente. Si l’envoi n’a pas eu lieu ou si la réception est incertaine, il vous prévient dans la fenêtre de changement ou dans le chat lié. La nouvelle CLI ne dispose pas de toute la conversation précédente.',
        'de-DE': 'Wechselst du in einem Bereich zu einer anderen CLI, fasst Navide die letzte Arbeit als Übergabe zusammen, sendet sie, sobald die neue CLI bereit ist, und danach die wartenden Nachrichten. Wurde die Übergabe nicht gesendet oder ist unklar, ob sie ankam, sagt dir Navide das im Wechselfenster oder im verbundenen Chat. Die neue CLI hat nicht das ganze bisherige Gespräch.',
        'pt-BR': 'Ao mudar um pane para outra CLI, o Navide resume o trabalho recente em uma passagem, envia quando a nova CLI está pronta e depois envia as mensagens na fila. Quando ela não foi enviada ou não dá para saber se chegou, ele avisa na janela da troca ou no chat vinculado. A nova CLI não tem toda a conversa anterior.',
        'ru-RU': 'Когда вы меняете CLI в панели на другую, Navide кратко описывает последнюю работу, передаёт это описание, как только новая CLI готова, а затем отправляет сообщения из очереди. Если описание не отправлено или неясно, дошло ли оно, Navide сообщит об этом в окне переключения или в привязанном чате. Всего прежнего разговора у новой CLI не будет.',
        'vi-VN': 'Khi bạn đổi pane sang một CLI khác, Navide tóm tắt công việc gần đây thành phần bàn giao, gửi vào khi CLI mới sẵn sàng, rồi gửi tiếp các tin nhắn đang chờ. Khi chưa gửi được hoặc không chắc đã tới nơi, Navide báo cho bạn trong cửa sổ chuyển đổi hoặc trong cuộc trò chuyện đã liên kết. CLI mới không có toàn bộ cuộc trò chuyện trước đó.',
      },
      {
        'zh-TW': '整批換帳號後，Claude 分格如果問要怎麼接回舊對話，會自動選「從摘要接續」。設定成自動完整接續的，照你的設定；換到 API 金鑰時和在 Windows 上，仍會問你。',
        'en-US': 'After a batch account switch, when a Claude pane asks how to return to the old conversation, resuming from the summary is chosen automatically. If you set it to resume in full automatically, your setting is followed. When switching to an API key, and on Windows, you are still asked.',
        'ja-JP': 'まとめてアカウントを切り替えたあと、Claude のペインが前の会話の再開方法をたずねたときは、要約からの再開を自動で選びます。全文を自動で再開する設定にしている場合は、その設定に従います。API キーに切り替えるときと Windows では、これまでどおり確認します。',
        'zh-CN': '整批换账号后，Claude 分格如果问要怎么接回旧对话，会自动选择从摘要接续。设置为自动完整接续的，按你的设置；换到 API 密钥时和在 Windows 上，仍会问你。',
        'ko-KR': '계정을 한꺼번에 전환한 뒤 Claude pane이 이전 대화를 어떻게 이어갈지 물으면 요약에서 이어가기를 자동으로 선택합니다. 전체를 자동으로 이어가도록 설정했다면 그 설정을 따릅니다. API 키로 전환할 때와 Windows에서는 여전히 물어봅니다.',
        'es-ES': 'Tras un cambio de cuenta en lote, si un pane de Claude pregunta cómo retomar la conversación anterior, se elige automáticamente retomarla desde el resumen. Si configuraste retomarla completa automáticamente, se respeta tu ajuste. Al cambiar a una clave de API, y en Windows, se te sigue preguntando.',
        'fr-FR': 'Après un changement de compte groupé, si un pane Claude demande comment reprendre l’ancienne conversation, la reprise depuis le résumé est choisie automatiquement. Si vous avez choisi la reprise complète automatique, votre réglage est respecté. Lors du passage à une clé API, et sous Windows, la question vous est toujours posée.',
        'de-DE': 'Fragt ein Claude-Bereich nach einem gesammelten Kontowechsel, wie das alte Gespräch fortgesetzt werden soll, wird automatisch das Fortsetzen aus der Zusammenfassung gewählt. Hast du das automatische vollständige Fortsetzen eingestellt, gilt deine Einstellung. Beim Wechsel zu einem API-Schlüssel und unter Windows wirst du weiterhin gefragt.',
        'pt-BR': 'Depois de uma troca de conta em lote, se um pane do Claude perguntar como retomar a conversa anterior, a opção de retomar pelo resumo é escolhida automaticamente. Se você configurou a retomada completa automática, vale a sua configuração. Ao trocar para uma chave de API, e no Windows, você ainda é consultado.',
        'ru-RU': 'Если после массовой смены аккаунта панель Claude спрашивает, как продолжить прежний разговор, автоматически выбирается продолжение из сводки. Если у вас настроено автоматическое полное продолжение, действует ваша настройка. При переходе на API-ключ и в Windows вопрос по-прежнему задаётся вам.',
        'vi-VN': 'Sau khi chuyển tài khoản hàng loạt, nếu pane Claude hỏi cách tiếp tục cuộc trò chuyện cũ, việc tiếp tục từ bản tóm tắt sẽ được tự động chọn. Nếu bạn đã đặt tự động tiếp tục đầy đủ thì theo cài đặt của bạn. Khi chuyển sang khóa API và trên Windows, bạn vẫn được hỏi.',
      },
      {
        'zh-TW': '沒有自動換帳號時，會告訴你原因。全部帳號都用完，而且知道恢復時間時，會告訴你最早什麼時候恢復。',
        'en-US': 'When the account is not switched automatically, you are told why. When every account is used up and the reset times are known, you are told the earliest one.',
        'ja-JP': 'アカウントが自動で切り替わらなかったときは、理由をお知らせします。すべてのアカウントを使い切り、回復時刻がわかっているときは、最も早い時刻をお知らせします。',
        'zh-CN': '没有自动换账号时，会告诉你原因。全部账号都用完，而且知道恢复时间时，会告诉你最早什么时候恢复。',
        'ko-KR': '계정이 자동으로 전환되지 않으면 이유를 알려 줍니다. 모든 계정이 소진되었고 복구 시간을 아는 경우에는 가장 빠른 복구 시간을 알려 줍니다.',
        'es-ES': 'Cuando la cuenta no cambia automáticamente, se te explica por qué. Si todas las cuentas están agotadas y se sabe cuándo se restablecen, se te indica la hora más próxima.',
        'fr-FR': 'Quand le compte ne change pas automatiquement, la raison vous est indiquée. Si tous les comptes sont épuisés et que l’heure de rétablissement est connue, la plus proche vous est indiquée.',
        'de-DE': 'Wird das Konto nicht automatisch gewechselt, erfährst du den Grund. Sind alle Konten aufgebraucht und ist bekannt, wann sie wieder verfügbar sind, wird dir der früheste Zeitpunkt genannt.',
        'pt-BR': 'Quando a conta não é trocada automaticamente, você é informado do motivo. Se todas as contas se esgotaram e o horário de renovação é conhecido, você vê o mais próximo.',
        'ru-RU': 'Если аккаунт не сменился автоматически, вы узнаете почему. Если исчерпаны все аккаунты и известно время восстановления, вам сообщат самое раннее.',
        'vi-VN': 'Khi tài khoản không được tự động chuyển, bạn sẽ được cho biết lý do. Khi mọi tài khoản đều hết hạn mức và biết thời gian khôi phục, bạn sẽ được báo thời điểm sớm nhất.',
      },
      {
        'zh-TW': 'Claude 分格有較新的對話還沒接上時，標題列會提醒你選要用哪一段。其他段不會刪除，也不會合併。',
        'en-US': 'When a Claude pane has a newer conversation it is not connected to yet, the title bar reminds you to choose which one to use. The others are not deleted or merged.',
        'ja-JP': 'Claude のペインに、まだつながっていない新しい会話があるときは、どれを使うか選ぶようタイトルバーでお知らせします。ほかの会話は削除も統合もされません。',
        'zh-CN': 'Claude 分格有较新的对话还没接上时，标题栏会提醒你选择要用哪一段。其他段不会删除，也不会合并。',
        'ko-KR': 'Claude pane에 아직 연결되지 않은 더 최근의 대화가 있으면 제목 표시줄에서 어느 대화를 쓸지 고르도록 알려 줍니다. 다른 대화는 삭제되거나 합쳐지지 않습니다.',
        'es-ES': 'Cuando un pane de Claude tiene una conversación más reciente a la que aún no está conectado, la barra de título te recuerda que elijas cuál usar. Las demás no se borran ni se combinan.',
        'fr-FR': 'Quand un pane Claude a une conversation plus récente à laquelle il n’est pas encore relié, la barre de titre vous rappelle de choisir laquelle utiliser. Les autres ne sont ni supprimées ni fusionnées.',
        'de-DE': 'Hat ein Claude-Bereich ein neueres Gespräch, mit dem er noch nicht verbunden ist, erinnert dich die Titelleiste daran, eines auszuwählen. Die anderen werden weder gelöscht noch zusammengeführt.',
        'pt-BR': 'Quando um pane do Claude tem uma conversa mais recente à qual ainda não está ligado, a barra de título lembra você de escolher qual usar. As outras não são excluídas nem mescladas.',
        'ru-RU': 'Если у панели Claude есть более новый разговор, к которому она ещё не подключена, строка заголовка напомнит выбрать, какой использовать. Остальные не удаляются и не объединяются.',
        'vi-VN': 'Khi pane Claude có cuộc trò chuyện mới hơn mà chưa nối vào, thanh tiêu đề sẽ nhắc bạn chọn dùng cuộc nào. Các cuộc khác không bị xóa cũng không bị gộp.',
      },
      {
        'zh-TW': '分格重開或收起時傳來的訊息會先留著，等它回來再送。重開 Navide 時已經等了 6 小時以上，或找不到那個分格的，會顯示失敗，並通知寄的分格。',
        'en-US': 'Messages that arrive while a pane is reopening or collapsed are kept and sent once it is back. If a message has already waited 6 hours or more when Navide is reopened, or its pane cannot be found, it is shown as failed and the sending pane is told.',
        'ja-JP': 'ペインの開き直し中や折りたたみ中に届いたメッセージは保管し、戻ってから送ります。Navide を開き直した時点で 6 時間以上待っていたもの、またはペインが見つからないものは失敗と表示し、送信元のペインに知らせます。',
        'zh-CN': '分格重开或收起时传来的消息会先留着，等它回来再送。重开 Navide 时已经等了 6 小时以上，或找不到那个分格的，会显示失败，并通知寄件的分格。',
        'ko-KR': 'pane이 다시 열리는 중이거나 접혀 있을 때 온 메시지는 보관했다가 pane이 돌아오면 보냅니다. Navide를 다시 열 때 이미 6시간 이상 기다렸거나 해당 pane을 찾을 수 없는 메시지는 실패로 표시하고 보낸 pane에 알립니다.',
        'es-ES': 'Los mensajes que llegan mientras un pane se reabre o está contraído se guardan y se envían cuando vuelve. Si al reabrir Navide un mensaje ya llevaba 6 horas o más esperando, o no se encuentra su pane, se muestra como fallido y se avisa al pane que lo envió.',
        'fr-FR': 'Les messages reçus pendant qu’un pane se rouvre ou est réduit sont conservés, puis envoyés à son retour. Si un message attendait déjà depuis 6 heures ou plus à la réouverture de Navide, ou si son pane est introuvable, il est affiché en échec et le pane expéditeur est prévenu.',
        'de-DE': 'Nachrichten, die ankommen, während ein Bereich neu geöffnet wird oder eingeklappt ist, werden aufbewahrt und gesendet, sobald er zurück ist. Hat eine Nachricht beim erneuten Öffnen von Navide schon 6 Stunden oder länger gewartet oder ist ihr Bereich nicht zu finden, wird sie als fehlgeschlagen angezeigt und der sendende Bereich informiert.',
        'pt-BR': 'Mensagens que chegam enquanto um pane está reabrindo ou recolhido ficam guardadas e são enviadas quando ele volta. Se, ao reabrir o Navide, uma mensagem já esperava há 6 horas ou mais, ou se o pane dela não for encontrado, ela aparece como falha e o pane que a enviou é avisado.',
        'ru-RU': 'Сообщения, пришедшие, пока панель переоткрывается или свёрнута, сохраняются и отправляются, когда она вернётся. Если при повторном открытии Navide сообщение ждало уже 6 часов или дольше либо его панель не найдена, оно показывается как неудавшееся, а панель-отправитель получает уведомление.',
        'vi-VN': 'Tin nhắn đến khi pane đang mở lại hoặc đang thu gọn sẽ được giữ lại và gửi khi pane trở lại. Nếu lúc mở lại Navide tin nhắn đã chờ từ 6 giờ trở lên, hoặc không tìm thấy pane đó, tin sẽ hiện là thất bại và pane gửi được thông báo.',
      },
      {
        'zh-TW': '無法確認對方有沒有收到時，會顯示「不確定是否送達」。請先看對方的畫面，再決定要不要重送。',
        'en-US': 'When Navide cannot confirm that a message was received, it shows “delivery unconfirmed”. Look at the other pane’s screen before you decide whether to send it again.',
        'ja-JP': '相手が受け取ったか確認できないときは「配信未確認」と表示します。相手の画面を見てから、送り直すかどうかを決めてください。',
        'zh-CN': '无法确认对方有没有收到时，会显示“不确定是否送达”。请先看对方的画面，再决定要不要重送。',
        'ko-KR': '상대가 받았는지 확인할 수 없으면 ‘전달 여부 미확인’으로 표시합니다. 상대 화면을 먼저 본 뒤 다시 보낼지 결정하세요.',
        'es-ES': 'Cuando no se puede confirmar que se recibió un mensaje, se muestra «entrega sin confirmar». Mira la pantalla del otro pane antes de decidir si lo reenvías.',
        'fr-FR': 'Quand la réception d’un message ne peut pas être confirmée, « remise non confirmée » s’affiche. Regardez l’écran de l’autre pane avant de décider de le renvoyer.',
        'de-DE': 'Lässt sich nicht bestätigen, dass eine Nachricht angekommen ist, steht dort „Zustellung nicht bestätigt“. Sieh dir zuerst den Bildschirm des anderen Bereichs an, bevor du sie erneut sendest.',
        'pt-BR': 'Quando não dá para confirmar que uma mensagem foi recebida, aparece “entrega não confirmada”. Veja a tela do outro pane antes de decidir se vai reenviar.',
        'ru-RU': 'Если нельзя подтвердить, что сообщение получено, показывается «доставка не подтверждена». Сначала посмотрите на экран другой панели, а потом решайте, отправлять ли снова.',
        'vi-VN': 'Khi không thể xác nhận bên kia đã nhận, sẽ hiện “chưa xác nhận đã gửi tới”. Hãy xem màn hình của bên kia trước khi quyết định có gửi lại không.',
      },
      {
        'zh-TW': '排程到點，視窗沒回應、叫不醒分格時，5 分鐘內會再試最多 3 次。還是不行，會通知你和建立排程的分格。',
        'en-US': 'When a schedule is due but the window does not respond and the pane cannot be woken, it tries again up to 3 times within 5 minutes. If that still fails, you and the pane that created the schedule are told.',
        'ja-JP': 'スケジュールの時刻になってもウィンドウが応答せず、ペインを起こせないときは、5 分以内に最大 3 回まで再試行します。それでもできないときは、あなたとスケジュールを作ったペインに知らせます。',
        'zh-CN': '定时任务到点，窗口没回应、叫不醒分格时，5 分钟内会再试最多 3 次。还是不行，会通知你和建立定时任务的分格。',
        'ko-KR': '예약 시간이 되었는데 창이 응답하지 않아 pane을 깨울 수 없으면 5분 안에 최대 3번 다시 시도합니다. 그래도 안 되면 사용자와 예약을 만든 pane에 알립니다.',
        'es-ES': 'Si llega la hora de una programación y la ventana no responde ni se puede despertar el pane, se reintenta hasta 3 veces en 5 minutos. Si aun así falla, se te avisa a ti y al pane que creó la programación.',
        'fr-FR': 'Si, à l’heure d’une tâche planifiée, la fenêtre ne répond pas et que le pane ne peut pas être réveillé, jusqu’à 3 nouvelles tentatives ont lieu en 5 minutes. En cas d’échec, vous et le pane qui a créé la tâche êtes prévenus.',
        'de-DE': 'Ist ein Zeitplan fällig, das Fenster reagiert aber nicht und der Bereich lässt sich nicht wecken, wird es innerhalb von 5 Minuten bis zu 3-mal erneut versucht. Klappt es dann immer noch nicht, werden du und der Bereich, der den Zeitplan angelegt hat, informiert.',
        'pt-BR': 'Quando chega a hora de um agendamento, mas a janela não responde e não dá para acordar o pane, há até 3 novas tentativas em 5 minutos. Se ainda falhar, você e o pane que criou o agendamento são avisados.',
        'ru-RU': 'Если наступило время расписания, а окно не отвечает и панель не удаётся разбудить, в течение 5 минут делается до 3 новых попыток. Если и это не помогло, уведомление получаете вы и панель, создавшая расписание.',
        'vi-VN': 'Khi đến giờ của lịch mà cửa sổ không phản hồi và không đánh thức được pane, Navide sẽ thử lại tối đa 3 lần trong 5 phút. Nếu vẫn không được, bạn và pane đã tạo lịch sẽ được thông báo.',
      },
      {
        'zh-TW': '你接手網頁後停手，會倒數並自動交還給 agent，按「先別動」可以留著。看起來有密碼、驗證碼或付款的頁面會等你。不想自動交還，可以在「一般」設定關掉。',
        'en-US': 'After you take over a web page and then stop, a countdown runs and the page goes back to the agent automatically; press “Not yet” to keep it. Pages that look like they have a password, a verification code or a payment wait for you. To turn this off, go to the General settings.',
        'ja-JP': 'Web ページの操作を引き取ったあとで手を止めると、カウントダウンのあと自動でエージェントに戻ります。「まだ待って」を押すと、そのまま使えます。パスワード、確認コード、支払いがありそうなページでは、あなたを待ちます。自動で戻したくないときは「一般」の設定でオフにできます。',
        'zh-CN': '你接手网页后停手，会倒数并自动交还给 agent，按“先别动”可以留着。看起来有密码、验证码或付款的页面会等你。不想自动交还，可以在“一般”设置关掉。',
        'ko-KR': '웹 페이지를 넘겨받은 뒤 손을 멈추면 카운트다운 후 자동으로 agent에게 돌아갑니다. ‘아직 안 돼요’를 누르면 계속 쓸 수 있습니다. 비밀번호, 인증 코드, 결제가 있어 보이는 페이지는 기다립니다. 자동으로 돌려주지 않으려면 ‘일반’ 설정에서 끄세요.',
        'es-ES': 'Si tomas el control de una página web y luego paras, empieza una cuenta atrás y la página vuelve sola al agente; pulsa «Todavía no» para conservarla. Las páginas que parecen tener una contraseña, un código de verificación o un pago te esperan. Puedes desactivarlo en los ajustes de «General».',
        'fr-FR': 'Si vous prenez la main sur une page web puis vous arrêtez, un compte à rebours démarre et la page revient automatiquement à l’agent ; cliquez sur « Pas encore » pour la garder. Les pages qui semblent contenir un mot de passe, un code de vérification ou un paiement vous attendent. Vous pouvez désactiver ce retour dans les réglages « Général ».',
        'de-DE': 'Übernimmst du eine Webseite und hörst dann auf, läuft ein Countdown und die Seite geht automatisch an den Agent zurück; mit „Noch nicht“ behältst du sie. Seiten, die nach Passwort, Bestätigungscode oder Zahlung aussehen, warten auf dich. Ausschalten kannst du das in den Einstellungen unter „Allgemein“.',
        'pt-BR': 'Se você assume uma página da web e depois para, uma contagem regressiva começa e a página volta sozinha para o agente; clique em “Ainda não” para ficar com ela. Páginas que parecem ter senha, código de verificação ou pagamento esperam por você. Para desligar isso, use as configurações em “Geral”.',
        'ru-RU': 'Если вы взяли управление веб-страницей и остановились, начинается обратный отсчёт и страница автоматически возвращается агенту; нажмите «Пока нет», чтобы оставить её себе. Страницы, похожие на ввод пароля, кода подтверждения или оплату, ждут вас. Отключить это можно в настройках «Общие».',
        'vi-VN': 'Khi bạn tiếp quản một trang web rồi dừng tay, sẽ có đếm ngược và trang tự động được trả lại cho agent; nhấn “Khoan đã” để giữ lại. Trang có vẻ chứa mật khẩu, mã xác minh hoặc thanh toán sẽ chờ bạn. Nếu không muốn tự động trả lại, bạn có thể tắt trong cài đặt “Chung”.',
      },
      {
        'zh-TW': '可能含有金鑰的 MCP 和提示詞，要你到電腦的「設定」，在 Navide Cloud 的「同步」按「確認同步」才會同步，Guard 關著也一樣；以前同步過的，更新後也要按一次。沒按之前，改過的不會同步到其他電腦，也不會另外提醒你。不是每一種金鑰都認得出來。',
        'en-US': 'MCP servers and prompts that may hold a key sync only after you go to Settings → Navide Cloud → Sync on the computer and press “Confirm and Sync”, even while Guard is off. Ones synced before also need it once after the update. Until you do, changes to them do not sync to your other computers, and you are not reminded separately. Not every kind of key is recognized.',
        'ja-JP': 'キーが含まれている可能性のある MCP サーバーとプロンプトは、コンピューターの「設定」にある Navide Cloud の「同期」で「確認して同期」を押すまで同期しません。Guard がオフでも同じです。以前に同期したものも、更新後に一度押す必要があります。押すまでは、変更した内容はほかのコンピューターに同期されず、別途お知らせもしません。すべての種類のキーを認識できるわけではありません。',
        'zh-CN': '可能含有密钥的 MCP 和提示词，要你到电脑的“设置”，在 Navide Cloud 的“同步”按“确认同步”才会同步，Guard 关着也一样；以前同步过的，更新后也要按一次。没按之前，改过的不会同步到其他电脑，也不会另外提醒你。不是每一种密钥都认得出来。',
        'ko-KR': '키가 들어 있을 수 있는 MCP 서버와 프롬프트는 컴퓨터의 ‘설정’에서 Navide Cloud의 ‘동기화’로 가서 ‘확인하고 동기화’를 눌러야 동기화되며, Guard가 꺼져 있어도 마찬가지입니다. 전에 동기화한 항목도 업데이트 후 한 번 눌러야 합니다. 누르기 전까지는 바뀐 내용이 다른 컴퓨터에 동기화되지 않으며, 따로 알려 드리지도 않습니다. 모든 종류의 키를 알아보지는 못합니다.',
        'es-ES': 'Los servidores MCP y los prompts que pueden contener una clave solo se sincronizan cuando pulsas «Confirmar y sincronizar» en el equipo, en «Ajustes» → Navide Cloud → «Sincronizar», también con Guard desactivado. Los que ya se sincronizaron también lo necesitan una vez tras la actualización. Hasta entonces, sus cambios no se sincronizan con tus otros equipos y no recibes ningún aviso aparte. No se reconocen todos los tipos de clave.',
        'fr-FR': 'Les serveurs MCP et les prompts pouvant contenir une clé ne sont synchronisés qu’après un clic sur « Confirmer et synchroniser » sur l’ordinateur, dans « Paramètres » → Navide Cloud → « Synchronisation », même quand Guard est désactivé. Ceux déjà synchronisés doivent aussi être confirmés une fois après la mise à jour. Tant que ce n’est pas fait, leurs modifications ne sont pas synchronisées avec vos autres ordinateurs, et aucun rappel séparé ne vous est envoyé. Tous les types de clés ne sont pas reconnus.',
        'de-DE': 'MCP-Server und Prompts, die einen Schlüssel enthalten könnten, werden erst synchronisiert, wenn du am Computer unter „Einstellungen“ → Navide Cloud → „Synchronisierung“ auf „Bestätigen und synchronisieren“ klickst, auch bei ausgeschaltetem Guard. Bereits synchronisierte musst du nach dem Update ebenfalls einmal bestätigen. Bis dahin werden ihre Änderungen nicht mit deinen anderen Computern synchronisiert, und du wirst nicht gesondert daran erinnert. Nicht jede Art von Schlüssel wird erkannt.',
        'pt-BR': 'Servidores MCP e prompts que podem conter uma chave só são sincronizados depois que você clica em “Confirmar e sincronizar” no computador, em “Configurações” → Navide Cloud → “Sincronização”, mesmo com o Guard desligado. Os já sincronizados também precisam disso uma vez após a atualização. Até lá, as alterações neles não são sincronizadas com seus outros computadores, e você não recebe nenhum aviso separado. Nem todos os tipos de chave são reconhecidos.',
        'ru-RU': 'Серверы MCP и промпты, которые могут содержать ключ, синхронизируются только после того, как вы нажмёте «Подтвердить и синхронизировать» на компьютере: «Настройки» → Navide Cloud → «Синхронизация», даже если Guard выключен. Синхронизированные ранее тоже нужно один раз подтвердить после обновления. Пока вы этого не сделаете, их изменения не синхронизируются с другими вашими компьютерами, и отдельного напоминания не будет. Распознаются не все виды ключей.',
        'vi-VN': 'Máy chủ MCP và prompt có thể chứa khóa chỉ được đồng bộ sau khi bạn vào “Cài đặt” trên máy tính, mở “Đồng bộ” trong Navide Cloud và nhấn “Xác nhận và đồng bộ”, kể cả khi Guard tắt. Những mục đã đồng bộ trước đây cũng cần nhấn một lần sau khi cập nhật. Trước khi bạn nhấn, các thay đổi của chúng không được đồng bộ sang máy tính khác của bạn, và bạn cũng không được nhắc riêng. Không phải loại khóa nào cũng được nhận ra.',
      },
      {
        'zh-TW': 'Guard 或「遮住金鑰和密碼」任一個關著，傳到聊天軟體的金鑰和密碼就不會遮住；以前 Guard 關著仍會遮住一部分，這一版起不再遮。需要遮蔽，請把兩個都打開。',
        'en-US': 'While either Guard or “Mask keys and passwords” is off, keys and passwords sent to chat apps are not hidden. Some used to be hidden even while Guard was off; from this version they are not. To hide them, turn both on.',
        'ja-JP': 'Guard と「キーとパスワードを隠す」のどちらかがオフのとき、チャットアプリに送るキーとパスワードは隠しません。これまでは Guard がオフでも一部を隠していましたが、このバージョンからは隠しません。隠すには、両方をオンにしてください。',
        'zh-CN': 'Guard 或“遮住密钥和密码”任何一个关着，发送到聊天软件的密钥和密码就不会遮住；以前 Guard 关着仍会遮住一部分，从这一版起不再遮。需要遮蔽，请把两个都打开。',
        'ko-KR': 'Guard와 ‘키와 비밀번호 가리기’ 중 하나라도 꺼져 있으면 채팅 앱으로 보내는 키와 비밀번호를 가리지 않습니다. 전에는 Guard가 꺼져 있어도 일부를 가렸지만, 이 버전부터는 가리지 않습니다. 가리려면 둘 다 켜세요.',
        'es-ES': 'Si Guard u «Ocultar claves y contraseñas» está desactivado, las claves y contraseñas que se envían a las apps de chat no se ocultan. Antes algunas se ocultaban aunque Guard estuviera desactivado; desde esta versión ya no. Para ocultarlas, activa los dos.',
        'fr-FR': 'Si Guard ou « Masquer les clés et les mots de passe » est désactivé, les clés et mots de passe envoyés aux applications de chat ne sont pas masqués. Auparavant, une partie l’était même avec Guard désactivé ; à partir de cette version, ce n’est plus le cas. Pour les masquer, activez les deux.',
        'de-DE': 'Ist Guard oder „Schlüssel und Passwörter unkenntlich machen“ ausgeschaltet, werden Schlüssel und Passwörter, die an Chat-Apps gesendet werden, nicht ausgeblendet. Bisher wurde ein Teil auch bei ausgeschaltetem Guard ausgeblendet; ab dieser Version nicht mehr. Schalte beide ein, um sie auszublenden.',
        'pt-BR': 'Se o Guard ou “Ocultar chaves e senhas” estiver desligado, as chaves e senhas enviadas aos apps de chat não são ocultadas. Antes, parte delas era ocultada mesmo com o Guard desligado; a partir desta versão, não mais. Para ocultá-las, ligue os dois.',
        'ru-RU': 'Если выключен Guard или «Скрывать ключи и пароли», ключи и пароли, отправляемые в чаты, не скрываются. Раньше часть скрывалась и при выключенном Guard; начиная с этой версии — нет. Чтобы скрывать их, включите оба параметра.',
        'vi-VN': 'Khi Guard hoặc “Ẩn khóa và mật khẩu” đang tắt, khóa và mật khẩu gửi tới ứng dụng trò chuyện sẽ không được ẩn. Trước đây một phần vẫn được ẩn dù Guard tắt; từ phiên bản này thì không. Muốn ẩn, hãy bật cả hai.',
      },
      {
        'zh-TW': '開頭是付費指令（例如 /upgrade、/usage-credits）時，你按的技能和循環、流程，還有開新分格時交代的工作，都不會送出。Claude 分格的 /fast、/code-review ultra 和 /ultrareview 也一樣，只有你自己按的技能和循環、自己同時問多個 AI、按「繼續」，還有 /fast off 照舊。要用時，請自己在分格裡輸入。',
        'en-US': 'When the text starts with a paid command (such as /upgrade or /usage-credits), a skill or loop you start, a pipeline, or the task given to a new pane is not sent. The same goes for /fast, /code-review ultra and /ultrareview in Claude panes, except in a skill or loop you start yourself, when you ask several AIs at once yourself, or when you press “Continue”; /fast off also works as before. To use one, type it in the pane yourself.',
        'ja-JP': '有料コマンド（/upgrade や /usage-credits など）で始まる場合、自分で実行したスキルやループ、パイプライン、新しいペインに渡す作業は送信されません。Claude のペインでの /fast、/code-review ultra、/ultrareview も同様ですが、自分で実行したスキルとループ、自分で複数の AI に同時に質問したとき、「続行」を押したとき、および /fast off はこれまでどおりです。使うときは、ペインに自分で入力してください。',
        'zh-CN': '开头是付费命令（例如 /upgrade、/usage-credits）时，你按的技能和循环、流程，以及开新分格时交代的工作，都不会发送。Claude 分格的 /fast、/code-review ultra 和 /ultrareview 也一样，只有你自己按的技能和循环、自己同时问多个 AI、按“继续”，以及 /fast off 照旧。要用时，请自己在分格里输入。',
        'ko-KR': '유료 명령(예: /upgrade, /usage-credits)으로 시작하면 직접 실행한 스킬과 루프, pipeline, 새 pane에 맡기는 작업은 전송되지 않습니다. Claude pane의 /fast, /code-review ultra, /ultrareview도 마찬가지지만, 직접 실행한 스킬과 루프, 직접 여러 AI에 동시에 질문할 때, ‘계속’을 누를 때, 그리고 /fast off는 전과 같습니다. 사용하려면 pane에 직접 입력하세요.',
        'es-ES': 'Si empieza con un comando de pago (como /upgrade o /usage-credits), no se envía una skill o un bucle que inicies, un pipeline ni la tarea que se da a un pane nuevo. Lo mismo ocurre con /fast, /code-review ultra y /ultrareview en los panes de Claude, salvo en una skill o un bucle que inicies tú, cuando preguntas tú a varias IA a la vez o cuando pulsas «Continuar»; /fast off también sigue igual. Para usar uno, escríbelo tú en el pane.',
        'fr-FR': 'Quand le texte commence par une commande payante (comme /upgrade ou /usage-credits), un skill ou une boucle que vous lancez, un pipeline ou la tâche donnée à un nouveau pane n’est pas envoyé. Il en va de même pour /fast, /code-review ultra et /ultrareview dans les panes Claude, sauf dans un skill ou une boucle que vous lancez vous-même, quand vous interrogez vous-même plusieurs IA à la fois ou quand vous cliquez sur « Continuer » ; /fast off fonctionne aussi comme avant. Pour en utiliser une, saisissez-la vous-même dans le pane.',
        'de-DE': 'Beginnt der Text mit einem kostenpflichtigen Befehl (etwa /upgrade oder /usage-credits), werden ein von dir gestarteter Skill oder Loop, eine Pipeline oder die Aufgabe für einen neuen Bereich nicht gesendet. Dasselbe gilt für /fast, /code-review ultra und /ultrareview in Claude-Bereichen, außer in einem Skill oder Loop, den du selbst startest, wenn du selbst mehrere KIs gleichzeitig fragst oder wenn du auf „Fortfahren“ klickst; auch /fast off funktioniert wie bisher. Wenn du einen solchen Befehl nutzen willst, gib ihn selbst im Bereich ein.',
        'pt-BR': 'Quando o texto começa com um comando pago (como /upgrade ou /usage-credits), uma skill ou um loop que você inicia, um pipeline ou a tarefa dada a um novo pane não é enviado. O mesmo vale para /fast, /code-review ultra e /ultrareview nos panes do Claude, exceto em uma skill ou um loop que você mesmo inicia, quando você mesmo pergunta a várias IAs ao mesmo tempo ou quando clica em “Continuar”; /fast off também continua como antes. Para usar um deles, digite você mesmo no pane.',
        'ru-RU': 'Если текст начинается с платной команды (например, /upgrade или /usage-credits), запущенный вами навык или цикл, Pipeline и задание для новой панели не отправляются. То же касается /fast, /code-review ultra и /ultrareview в панелях Claude, кроме случаев, когда вы сами запускаете навык или цикл, сами задаёте вопрос сразу нескольким ИИ или нажимаете «Продолжить»; /fast off тоже работает как раньше. Чтобы использовать такую команду, введите её в панели сами.',
        'vi-VN': 'Khi nội dung bắt đầu bằng lệnh trả phí (chẳng hạn /upgrade hoặc /usage-credits), skill hoặc vòng lặp bạn chạy, pipeline và công việc giao cho pane mới sẽ không được gửi. /fast, /code-review ultra và /ultrareview trong pane Claude cũng vậy, trừ skill hoặc vòng lặp do chính bạn chạy, khi chính bạn hỏi nhiều AI cùng lúc, hoặc khi bạn nhấn “Tiếp tục”; /fast off cũng vẫn như trước. Muốn dùng, hãy tự nhập trong pane.',
      },
      {
        'zh-TW': '你沒有允許 Agent 使用的 API 金鑰，下面這些都不會再用：AI 啟動或繼續流程、同時問多個 AI、替分格換 CLI、在回覆裡點名開新分格；AI 建的、會啟動流程的排程；AI 改過、由排程或 webhook 啟動的流程；外掛自己開的 AI 對話。更新後你叫 AI 建的排程、改的流程不算。以前 AI 建的這種排程，會用到這種金鑰的都會停，打開它按一次「儲存」就能恢復。要讓它們用，請到「設定 → 帳號」打開「允許 Agent 用這把金鑰開分格」（會計費）。（完整情況見更新紀錄）',
        'en-US': 'An API key you have not opened to agents is no longer used when an AI starts or continues a pipeline, asks several AIs at once, changes a pane’s CLI, or opens new panes by naming them in a reply; nor by schedules an AI created that start a pipeline, by pipelines an AI changed when a schedule or webhook starts them, or by AI conversations a plugin opens by itself. Schedules you ask an AI to create, and pipelines you ask it to change, after the update do not count. All such schedules an AI created earlier that would use such a key stop; open one and press “Save” once to bring it back. To let them use the key, turn on “Let agents open panes with this key” in Settings → Accounts (usage is billed). The changelog lists every case.',
        'ja-JP': 'エージェントに許可していない API キーは、次の場合には使われなくなります。AI がパイプラインを開始・続行する、複数の AI に同時に質問する、ペインの CLI を変える、返信で名前を挙げて新しいペインを開く場合。AI が作成した、パイプラインを開始するスケジュール。AI が変更し、スケジュールや webhook で開始されるパイプライン。プラグインが自分で開く AI の会話。更新後にあなたが AI に頼んで作成したスケジュールと変更したパイプラインは対象外です。以前 AI が作成したこの種のスケジュールのうち、このようなキーを使うものはすべて止まります。開いて「保存」を 1 回押すと元に戻ります。使えるようにするには、「設定 → アカウント」で「エージェントがこのキーでペインを開くことを許可」をオンにしてください（課金されます）。（すべてのケースは変更履歴をご覧ください）',
        'zh-CN': '你没有允许 Agent 使用的 API 密钥，下面这些都不会再用：AI 启动或继续流程、同时问多个 AI、替分格换 CLI、在回复里点名开新分格；AI 建立的、会启动流程的定时任务；AI 改过、由定时任务或 webhook 启动的流程；插件自己开的 AI 对话。更新后你叫 AI 建立的定时任务、修改的流程不算。以前 AI 建立的这种定时任务，会用到这种密钥的都会停，打开它按一次“保存”就能恢复。要让它们用，请到“设置 → 账号”打开“允许 Agent 用这个密钥开分格”（会计费）。（完整情况见更新日志）',
        'ko-KR': '에이전트에 허용하지 않은 API 키는 다음 경우에 더 이상 사용되지 않습니다. AI가 pipeline을 시작하거나 이어서 실행할 때, 여러 AI에게 한꺼번에 물을 때, pane의 CLI를 바꿀 때, 답장에서 이름을 지정해 새 pane을 열 때. AI가 만든, pipeline을 시작하는 예약. AI가 변경했고 예약이나 webhook으로 시작되는 pipeline. 플러그인이 스스로 여는 AI 대화. 업데이트 후 직접 AI에게 만들라고 한 예약과 바꾸라고 한 pipeline은 해당하지 않습니다. 이전에 AI가 만든 이런 예약 중 이런 키를 사용하게 되는 것은 모두 멈추며, 열어서 ‘저장’을 한 번 누르면 다시 작동합니다. 사용하게 하려면 ‘설정 → 계정’에서 ‘에이전트가 이 키로 패널을 열도록 허용’을 켜세요(요금이 청구됩니다). 전체 경우는 변경 기록을 참고하세요.',
        'es-ES': 'Una clave de API que no has permitido a los agentes ya no se usa en estos casos: cuando una IA inicia o continúa un pipeline, pregunta a varias IA a la vez, cambia la CLI de un pane o abre panes nuevos nombrándolos en una respuesta; programaciones creadas por una IA que inician un pipeline; pipelines que una IA ha cambiado, cuando los inicia una programación o un webhook; y conversaciones de IA que un plugin abre por su cuenta. No cuentan las programaciones que pidas crear a una IA, ni los pipelines que le pidas cambiar, después de actualizar. Todas las programaciones de este tipo creadas antes por una IA que usarían una clave así se detienen; abre una y pulsa «Guardar» una vez para recuperarla. Para permitir el uso de la clave, activa «Permitir que los agentes abran paneles con esta clave» en Ajustes → Cuentas (se cobra según el uso). El registro de cambios recoge todos los casos.',
        'fr-FR': 'Une clé API que vous n’avez pas autorisée pour les agents n’est plus utilisée dans ces cas : quand une IA lance ou poursuit un pipeline, interroge plusieurs IA à la fois, change la CLI d’un pane ou ouvre de nouveaux panes en les nommant dans une réponse ; les tâches planifiées créées par une IA qui lancent un pipeline ; les pipelines modifiés par une IA, quand une tâche planifiée ou un webhook les lance ; et les conversations IA qu’un plugin ouvre de lui-même. Les tâches que vous demandez à une IA de créer et les pipelines que vous lui demandez de modifier après la mise à jour ne comptent pas. Toutes les tâches de ce type créées auparavant par une IA et qui utiliseraient une telle clé s’arrêtent ; ouvrez-en une et appuyez une fois sur « Enregistrer » pour la rétablir. Pour autoriser la clé, activez « Autoriser les agents à ouvrir des panneaux avec cette clé » dans Paramètres → Comptes (facturé à l’usage). Le journal des modifications présente tous les cas.',
        'de-DE': 'Ein API-Schlüssel, den du nicht für Agenten freigegeben hast, wird in diesen Fällen nicht mehr verwendet: wenn eine KI eine Pipeline startet oder fortsetzt, mehrere KIs gleichzeitig fragt, die CLI eines Bereichs wechselt oder neue Bereiche öffnet, indem sie sie in einer Antwort nennt; bei von einer KI erstellten Zeitplänen, die eine Pipeline starten; bei von einer KI geänderten Pipelines, wenn ein Zeitplan oder Webhook sie startet; und bei KI-Unterhaltungen, die ein Plugin von sich aus öffnet. Zeitpläne, die du eine KI nach dem Update erstellen lässt, und Pipelines, die du sie ändern lässt, zählen nicht. Alle früher von einer KI erstellten Zeitpläne dieser Art, die einen solchen Schlüssel verwenden würden, halten an; öffne einen und klicke einmal auf „Speichern“, damit er wieder läuft. Um den Schlüssel zu erlauben, schalte unter „Einstellungen → Konten“ die Option „Agenten dürfen mit diesem Schlüssel Bereiche öffnen“ ein (Abrechnung nach Verbrauch). Alle Fälle stehen im Änderungsprotokoll.',
        'pt-BR': 'Uma chave de API que você não liberou para agentes não é mais usada nestes casos: quando uma IA inicia ou continua um pipeline, pergunta a várias IAs de uma vez, troca a CLI de um pane ou abre novos panes citando-os em uma resposta; agendamentos criados por uma IA que iniciam um pipeline; pipelines alterados por uma IA, quando um agendamento ou webhook os inicia; e conversas de IA que um plugin abre por conta própria. Agendamentos que você pede a uma IA para criar e pipelines que pede para alterar depois da atualização não contam. Todos os agendamentos desse tipo criados antes por uma IA que usariam uma chave assim param; abra um e clique em “Salvar” uma vez para voltar a usá-lo. Para permitir a chave, ative “Permitir que agentes abram painéis com esta chave” em Configurações → Contas (cobrado por uso). O registro de alterações traz todos os casos.',
        'ru-RU': 'API-ключ, который вы не разрешили агентам, больше не используется в следующих случаях: когда ИИ запускает или продолжает Pipeline, спрашивает сразу несколько ИИ, меняет CLI панели или открывает новые панели, называя их в ответе; в созданных ИИ расписаниях, которые запускают Pipeline; в изменённых ИИ Pipelines, когда их запускает расписание или webhook; и в диалогах с ИИ, которые плагин открывает сам. Расписания, которые вы поручили ИИ создать, и Pipelines, которые поручили изменить, после обновления не считаются. Все такие расписания, созданные ИИ раньше, которые использовали бы такой ключ, останавливаются; откройте расписание и один раз нажмите «Сохранить», чтобы вернуть его. Чтобы разрешить использование ключа, включите «Разрешить агентам открывать панели с этим ключом» в разделе «Настройки → Аккаунты» (оплата по расходу). Все случаи перечислены в журнале изменений.',
        'vi-VN': 'Khóa API bạn chưa cho phép agent dùng sẽ không còn được dùng trong các trường hợp sau: AI khởi chạy hoặc tiếp tục pipeline, hỏi nhiều AI cùng lúc, đổi CLI của pane, hoặc mở pane mới bằng cách nêu tên trong câu trả lời; lịch do AI tạo có khởi chạy pipeline; pipeline đã bị AI thay đổi, khi được lịch hoặc webhook khởi chạy; và cuộc trò chuyện AI do plugin tự mở. Lịch bạn nhờ AI tạo và pipeline bạn nhờ AI thay đổi sau khi cập nhật thì không tính. Mọi lịch loại này do AI tạo trước đây mà sẽ dùng khóa như vậy đều dừng; hãy mở lịch và nhấn “Lưu” một lần để khôi phục. Muốn cho phép dùng khóa, hãy bật “Cho phép agent mở khung bằng khóa này” trong Cài đặt → Tài khoản (tính phí theo mức sử dụng). Xem đầy đủ các trường hợp trong nhật ký thay đổi.',
      },
      {
        'zh-TW': '訂閱帳號的額度用完、分格自動改用 API 金鑰後，額度回來時不會自動換回，會繼續用金鑰、依用量計費。要換回，請打開任一個 Claude 分格的帳號清單，按「全部改為跟隨」。如果使用中的帳號本身就是 API 金鑰，請改在有開「跟隨帳號切換」的 Claude 分格，從它的帳號清單選一個已登入的帳號。',
        'en-US': 'After a subscription account runs out of quota and a pane moves to an API key automatically, it does not switch back by itself when the quota returns: it keeps using the key, billed by usage. To go back, open the account list of a Claude pane and press “Make All Follow”. If your active account is an API key itself, go to a Claude pane with “Follow account switch” turned on and choose a signed-in account in its account list instead.',
        'ja-JP': 'サブスクリプションアカウントのクォータを使い切り、ペインが自動で API キーに切り替わった後は、クォータが戻っても自動では元に戻りません。キーを使い続け、使用量に応じて課金されます。戻すには、いずれかの Claude ペインのアカウント一覧を開いて「すべて追従にする」を押してください。使用中のアカウント自体が API キーの場合は、代わりに「アカウント切り替えに追従」がオンの Claude ペインで、そのアカウント一覧からログイン済みのアカウントを選んでください。',
        'zh-CN': '订阅账号的额度用完、分格自动改用 API 密钥后，额度恢复时不会自动换回，会继续用密钥、按用量计费。要换回，请打开任一个 Claude 分格的账号列表，按“全部改为跟随”。如果使用中的账号本身就是 API 密钥，请改在已打开“跟随账号切换”的 Claude 分格，从它的账号列表选一个已登录的账号。',
        'ko-KR': '구독 계정의 할당량을 다 써서 pane이 자동으로 API 키로 바뀐 뒤에는, 할당량이 돌아와도 자동으로 되돌아가지 않습니다. 키를 계속 사용하며 사용량에 따라 요금이 청구됩니다. 되돌리려면 아무 Claude pane의 계정 목록을 열고 ‘모두 따라가게 하기’를 누르세요. 사용 중인 계정 자체가 API 키라면, 대신 ‘계정 전환 따라가기’가 켜져 있는 Claude pane의 계정 목록에서 로그인된 계정을 고르세요.',
        'es-ES': 'Cuando una cuenta de suscripción agota su cuota y un pane pasa automáticamente a una clave de API, no vuelve por sí solo al recuperarse la cuota: sigue usando la clave y se cobra según el uso. Para volver, abre la lista de cuentas de un pane de Claude y pulsa «Hacer que todos sigan». Si tu cuenta activa es una clave de API, ve en su lugar a un pane de Claude con «Seguir el cambio de cuenta» activado y elige en su lista de cuentas una cuenta con la sesión iniciada.',
        'fr-FR': 'Quand un compte d’abonnement est épuisé et qu’un pane passe automatiquement à une clé API, il ne revient pas de lui-même au retour du quota : il continue d’utiliser la clé, facturée à l’usage. Pour revenir, ouvrez la liste des comptes d’un pane Claude et appuyez sur « Faire tout suivre ». Si votre compte actif est lui-même une clé API, allez plutôt dans un pane Claude où « Suivre le changement de compte » est activé et choisissez un compte connecté dans sa liste des comptes.',
        'de-DE': 'Wenn das Kontingent eines Abo-Kontos aufgebraucht ist und ein Bereich automatisch zu einem API-Schlüssel wechselt, wechselt er nicht von selbst zurück, sobald das Kontingent wieder da ist: Er verwendet weiter den Schlüssel, abgerechnet nach Verbrauch. Um zurückzuwechseln, öffne die Kontoliste eines Claude-Bereichs und klicke auf „Alle folgen lassen“. Ist dein aktives Konto selbst ein API-Schlüssel, geh stattdessen zu einem Claude-Bereich, bei dem „Kontowechsel folgen“ eingeschaltet ist, und wähle in seiner Kontoliste ein angemeldetes Konto.',
        'pt-BR': 'Quando uma conta de assinatura esgota a cota e um pane passa automaticamente para uma chave de API, ele não volta sozinho quando a cota retorna: continua usando a chave, com cobrança por uso. Para voltar, abra a lista de contas de um pane do Claude e clique em “Fazer todos acompanharem”. Se a sua conta ativa for uma chave de API, vá em vez disso a um pane do Claude com “Acompanhar a troca de conta” ativado e escolha uma conta conectada na lista de contas dele.',
        'ru-RU': 'Когда квота аккаунта с подпиской исчерпана и панель автоматически перешла на API-ключ, она не вернётся сама после восстановления квоты: ключ продолжит использоваться с оплатой по расходу. Чтобы вернуться, откройте список аккаунтов любой панели Claude и нажмите «Сделать все следующими». Если активный аккаунт сам является API-ключом, вместо этого перейдите в панель Claude, где включено «Следовать за переключением аккаунта», и выберите в её списке аккаунтов аккаунт с выполненным входом.',
        'vi-VN': 'Khi tài khoản thuê bao hết hạn mức và pane tự động chuyển sang khóa API, pane sẽ không tự chuyển lại khi hạn mức hồi phục: pane tiếp tục dùng khóa và tính phí theo mức sử dụng. Muốn quay lại, hãy mở danh sách tài khoản của một pane Claude bất kỳ và nhấn “Cho tất cả đi theo”. Nếu chính tài khoản đang dùng là khóa API, thay vào đó hãy vào một pane Claude đang bật “Đi theo khi chuyển tài khoản” và chọn một tài khoản đã đăng nhập trong danh sách tài khoản của pane đó.',
      },
      {
        'zh-TW': 'Guard 總開關和「遮住金鑰和密碼」都開著時，傳到聊天軟體的文字和檔名，會遮住認得出來的金鑰和密碼，不保證每一種都遮得到。任一個關閉時，金鑰和密碼照原文傳送，不會遮住；以前 Guard 關閉時仍會遮住私鑰，以及部分金鑰和密碼，這一版起不再遮。需要遮蔽，請把兩個都打開。',
        'en-US': 'While the Guard master switch and “Mask keys and passwords” are both on, the keys and passwords it recognizes are hidden in text and file names sent to chat apps; not every kind is guaranteed to be hidden. While either is off, keys and passwords are sent as they are and are not hidden. Private keys, and some keys and passwords, used to be hidden even while Guard was off; from this version they are not. To hide them, turn both on.',
        'ja-JP': 'Guard のメインスイッチと「キーとパスワードを隠す」が両方オンのとき、チャットアプリに送るテキストとファイル名では、認識できたキーとパスワードを隠します。すべての種類を隠せるとは限りません。どちらかがオフのときは、キーとパスワードをそのまま送り、隠しません。これまでは Guard がオフでも秘密鍵と一部のキーやパスワードを隠していましたが、このバージョンからは隠しません。隠すには、両方をオンにしてください。',
        'zh-CN': 'Guard 总开关和“遮住密钥和密码”都开着时，发送到聊天软件的文字和文件名，会遮住认得出来的密钥和密码，不保证每一种都遮得到。任何一个关闭时，密钥和密码按原文发送，不会遮住；以前 Guard 关闭时仍会遮住私钥，以及部分密钥和密码，从这一版起不再遮。需要遮蔽，请把两个都打开。',
        'ko-KR': 'Guard 마스터 스위치와 ‘키와 비밀번호 가리기’가 모두 켜져 있으면 채팅 앱으로 보내는 텍스트와 파일 이름에서 알아볼 수 있는 키와 비밀번호를 가립니다. 모든 종류를 가린다고 보장하지는 않습니다. 둘 중 하나라도 꺼져 있으면 키와 비밀번호를 가리지 않고 그대로 보냅니다. 전에는 Guard가 꺼져 있어도 개인 키와 일부 키 및 비밀번호를 가렸지만, 이 버전부터는 가리지 않습니다. 가리려면 둘 다 켜세요.',
        'es-ES': 'Con el interruptor general de Guard y «Ocultar claves y contraseñas» activados, en el texto y los nombres de archivo que se envían a las apps de chat se ocultan las claves y contraseñas que se reconocen; no se garantiza que se oculten todos los tipos. Si alguno de los dos está desactivado, las claves y contraseñas se envían tal cual y no se ocultan. Antes, las claves privadas y algunas claves y contraseñas se ocultaban aunque Guard estuviera desactivado; a partir de esta versión, ya no. Para ocultarlas, activa los dos.',
        'fr-FR': 'Quand l’interrupteur principal de Guard et « Masquer les clés et les mots de passe » sont tous deux activés, les clés et mots de passe reconnus sont masqués dans le texte et les noms de fichiers envoyés aux applications de chat ; il n’est pas garanti que tous les types le soient. Si l’un des deux est désactivé, les clés et mots de passe sont envoyés tels quels et ne sont pas masqués. Auparavant, les clés privées, ainsi que certaines clés et certains mots de passe, étaient masqués même quand Guard était désactivé ; à partir de cette version, ils ne le sont plus. Pour les masquer, activez les deux.',
        'de-DE': 'Sind der Guard-Hauptschalter und „Schlüssel und Passwörter unkenntlich machen“ beide eingeschaltet, werden erkannte Schlüssel und Passwörter in Texten und Dateinamen ausgeblendet, die an Chat-Apps gesendet werden; dass jede Art ausgeblendet wird, ist nicht garantiert. Ist einer von beiden ausgeschaltet, werden Schlüssel und Passwörter unverändert gesendet und nicht ausgeblendet. Bisher wurden private Schlüssel sowie einige Schlüssel und Passwörter auch bei ausgeschaltetem Guard ausgeblendet; ab dieser Version nicht mehr. Zum Ausblenden schalte beide ein.',
        'pt-BR': 'Com a “Chave geral do Guard” e “Ocultar chaves e senhas” ligadas, as chaves e senhas reconhecidas são ocultadas no texto e nos nomes de arquivos enviados aos apps de chat; não há garantia de que todos os tipos sejam ocultados. Se uma das duas estiver desligada, as chaves e senhas são enviadas como estão e não são ocultadas. Antes, as chaves privadas e algumas chaves e senhas eram ocultadas mesmo com o Guard desligado; a partir desta versão, não são mais. Para ocultá-las, ligue as duas.',
        'ru-RU': 'Когда включены и главный переключатель Guard, и «Скрывать ключи и пароли», в тексте и именах файлов, которые отправляются в чаты, скрываются распознанные ключи и пароли; не гарантируется, что будут скрыты все виды. Когда хотя бы один из них выключен, ключи и пароли отправляются как есть и не скрываются. Раньше закрытые ключи, а также некоторые ключи и пароли скрывались даже при выключенном Guard; начиная с этой версии они не скрываются. Чтобы скрывать их, включите оба.',
        'vi-VN': 'Khi công tắc chính của Guard và “Ẩn khóa và mật khẩu” đều đang bật, các khóa và mật khẩu nhận ra được sẽ được ẩn trong văn bản và tên tệp gửi tới ứng dụng trò chuyện; không bảo đảm mọi loại đều được ẩn. Khi một trong hai tắt, khóa và mật khẩu được gửi nguyên văn và không được ẩn. Trước đây, khóa riêng tư cùng một số khóa và mật khẩu vẫn được ẩn khi Guard tắt; từ phiên bản này thì không còn nữa. Nếu cần ẩn, hãy bật cả hai.',
      },
      {
        'zh-TW': '不管開或關：正在使用的聊天機器人，憑證仍會遮；帳號選單裡的 Email、群組裡的分享連結，仍會遮住、縮短或不顯示；分格傳到聊天的檔案，內容不會遮。手機上的提問、回覆和確認卡跟著 Guard 開關：Guard 和「遮住金鑰和密碼」都開著時，認得出來的金鑰和密碼會遮住，這一版多認得幾種寫法；任一個關著時照原文。不管開或關，AI 要改設定時，確認卡上認得出來的金鑰和密碼都會遮。太長的內容只顯示前面一段；送到手機的內容會經過我們的伺服器。',
        'en-US': 'Whether Guard is on or off: the credentials of the chat bots you use with Navide are still hidden; email addresses in the account menu and share links in groups are still hidden, shortened or left out; the contents of files a pane sends to a chat are not hidden. On your phone, questions, replies and confirmation cards follow the Guard switch: while Guard and “Mask keys and passwords” are both on, recognized keys and passwords are hidden, including a few more forms from this version; while either is off, they are shown as written. Either way, keys and passwords recognized on the card for a setting an AI wants to change are hidden. Only the beginning of very long content is shown. What is sent to your phone passes through our server.',
        'ja-JP': 'Guard のオン・オフにかかわらず、使用中のチャットボットの認証情報は引き続き隠します。アカウントメニューのメールアドレスとグループ内の共有リンクは、引き続き、隠す、短くする、表示しない、のいずれかになります。ペインがチャットに送るファイルの中身は隠しません。スマートフォンに表示される質問、返信、確認カードは Guard のスイッチに連動します。Guard と「キーとパスワードを隠す」が両方オンのときは、認識できたキーとパスワードを隠し、このバージョンから認識できる形式が増えました。どちらかがオフのときは、そのまま表示します。オン・オフにかかわらず、AI が設定を変えようとするときの確認カードでは、認識できたキーとパスワードを隠します。長すぎる内容は最初の部分だけを表示します。スマートフォンに送る内容は、当社のサーバーを経由します。',
        'zh-CN': '不管开或关：正在使用的聊天机器人，凭证仍会遮；账号菜单里的 Email、群组里的分享链接，仍会遮住、缩短或不显示；分格发送到聊天的文件，内容不会遮。手机上的提问、回复和确认卡跟随 Guard 开关：Guard 和“遮住密钥和密码”都开着时，认得出来的密钥和密码会遮住，这一版多认得几种写法；任何一个关着时按原文显示。不管开或关，AI 要改设置时，确认卡上认得出来的密钥和密码都会遮。太长的内容只显示前面一段；发送到手机的内容会经过我们的服务器。',
        'ko-KR': 'Guard가 켜져 있든 꺼져 있든, 사용 중인 채팅 봇의 인증 정보는 계속 가립니다. 계정 메뉴의 이메일과 그룹의 공유 링크는 계속 가리거나 줄여서 표시하거나, 아예 표시하지 않습니다. pane이 채팅으로 보내는 파일의 내용은 가리지 않습니다. 휴대폰의 질문, 답변, 확인 카드는 Guard 스위치를 따릅니다. Guard와 ‘키와 비밀번호 가리기’가 모두 켜져 있으면 알아볼 수 있는 키와 비밀번호를 가리며, 이 버전부터 알아보는 형식이 몇 가지 늘었습니다. 둘 중 하나라도 꺼져 있으면 그대로 표시합니다. 켜져 있든 꺼져 있든, AI가 설정을 바꾸려 할 때의 확인 카드에서는 알아볼 수 있는 키와 비밀번호를 가립니다. 너무 긴 내용은 앞부분만 표시합니다. 휴대폰으로 보내는 내용은 저희 서버를 거칩니다.',
        'es-ES': 'Tanto si Guard está activado como si no: las credenciales de los bots de chat que usas con Navide siguen ocultas; los correos del menú de cuentas y los enlaces compartidos en grupos se siguen ocultando, acortando u omitiendo; el contenido de los archivos que un pane envía a un chat no se oculta. En el teléfono, las preguntas, las respuestas y las tarjetas de confirmación dependen del interruptor de Guard: con Guard y «Ocultar claves y contraseñas» activados, se ocultan las claves y contraseñas que se reconocen, con algunas formas más desde esta versión; si alguno está desactivado, se muestran tal cual. En ambos casos, en la tarjeta de un ajuste que una IA quiere cambiar se ocultan las claves y contraseñas que se reconocen. Si el contenido es demasiado largo, solo se muestra el principio. Lo que se envía a tu teléfono pasa por nuestro servidor.',
        'fr-FR': 'Que Guard soit activé ou non : les identifiants des bots de chat que vous utilisez avec Navide restent masqués ; les adresses e-mail du menu des comptes et les liens de partage dans les groupes restent masqués, raccourcis ou omis ; le contenu des fichiers qu’un pane envoie dans un chat n’est pas masqué. Sur le téléphone, les questions, les réponses et les cartes de confirmation suivent l’interrupteur de Guard : quand Guard et « Masquer les clés et les mots de passe » sont tous deux activés, les clés et mots de passe reconnus sont masqués, avec quelques formes de plus à partir de cette version ; si l’un des deux est désactivé, ils s’affichent tels quels. Dans les deux cas, les clés et mots de passe reconnus sur la carte d’un réglage qu’une IA veut modifier sont masqués. Seul le début d’un contenu trop long est affiché. Ce qui est envoyé à votre téléphone passe par notre serveur.',
        'de-DE': 'Unabhängig davon, ob Guard ein- oder ausgeschaltet ist: Die Zugangsdaten der Chat-Bots, die du mit Navide verwendest, werden weiterhin ausgeblendet. E-Mail-Adressen im Kontomenü und Freigabelinks in Gruppen werden weiterhin ausgeblendet, gekürzt oder weggelassen. Der Inhalt von Dateien, die ein Bereich an einen Chat sendet, wird nicht ausgeblendet. Auf dem Smartphone richten sich Fragen, Antworten und Bestätigungskarten nach dem Guard-Schalter: Sind Guard und „Schlüssel und Passwörter unkenntlich machen“ beide eingeschaltet, werden erkannte Schlüssel und Passwörter ausgeblendet, ab dieser Version einige Formen mehr; ist einer von beiden ausgeschaltet, werden sie unverändert angezeigt. In beiden Fällen werden auf der Karte zu einer Einstellung, die eine KI ändern will, erkannte Schlüssel und Passwörter ausgeblendet. Von zu langen Inhalten wird nur der Anfang angezeigt. Was an dein Smartphone gesendet wird, läuft über unseren Server.',
        'pt-BR': 'Com o Guard ligado ou desligado: as credenciais dos bots de chat que você usa com o Navide continuam ocultas; os e-mails no menu de contas e os links de compartilhamento em grupos continuam sendo ocultados, encurtados ou omitidos; o conteúdo dos arquivos que um pane envia a um chat não é ocultado. No celular, as perguntas, as respostas e os cartões de confirmação seguem a chave do Guard: com o Guard e “Ocultar chaves e senhas” ligados, as chaves e senhas reconhecidas são ocultadas, com mais algumas formas a partir desta versão; se um dos dois estiver desligado, elas aparecem como estão. Nos dois casos, no cartão de uma configuração que uma IA quer mudar, as chaves e senhas reconhecidas são ocultadas. Se o conteúdo for longo demais, só o começo é mostrado. O que é enviado ao seu celular passa pelo nosso servidor.',
        'ru-RU': 'Независимо от того, включён Guard или нет: учётные данные чат-ботов, которых вы используете с Navide, по-прежнему скрываются; адреса электронной почты в меню аккаунтов и ссылки для общего доступа в группах по-прежнему скрываются, сокращаются или не показываются; содержимое файлов, которые панель отправляет в чат, не скрывается. На телефоне вопросы, ответы и карточки подтверждения зависят от переключателя Guard: когда включены и Guard, и «Скрывать ключи и пароли», распознанные ключи и пароли скрываются, с этой версии — ещё в нескольких формах; когда хотя бы один из них выключен, они показываются как есть. В обоих случаях на карточке настройки, которую хочет изменить ИИ, распознанные ключи и пароли скрываются. От слишком длинного содержимого показывается только начало. Всё, что отправляется на телефон, проходит через наш сервер.',
        'vi-VN': 'Dù Guard bật hay tắt: thông tin xác thực của các bot chat bạn đang dùng với Navide vẫn được ẩn; email trong menu tài khoản và liên kết chia sẻ trong nhóm vẫn được ẩn, rút ngắn hoặc không hiển thị; nội dung các tệp mà pane gửi vào cuộc trò chuyện không được ẩn. Trên điện thoại, câu hỏi, câu trả lời và thẻ xác nhận theo công tắc Guard: khi Guard và “Ẩn khóa và mật khẩu” đều bật, các khóa và mật khẩu nhận ra được sẽ được ẩn, từ phiên bản này nhận ra thêm vài dạng; khi một trong hai tắt, chúng hiển thị nguyên văn. Dù bật hay tắt, trên thẻ xác nhận khi AI muốn đổi cài đặt, các khóa và mật khẩu nhận ra được đều được ẩn. Nội dung quá dài chỉ hiển thị phần đầu. Nội dung gửi tới điện thoại sẽ đi qua máy chủ của chúng tôi.',
      },
      {
        'zh-TW': '刪除 MCP 時，其他開著 MCP 同步的電腦也會移除，那裡填的金鑰也會不見。',
        'en-US': 'When you delete an MCP server, your other computers with MCP sync on remove it too, along with the keys filled in there.',
        'ja-JP': 'MCP サーバーを削除すると、MCP の同期がオンになっているほかのコンピューターからも削除され、そこで入力したキーも失われます。',
        'zh-CN': '删除 MCP 时，其他开着 MCP 同步的电脑也会移除，那里填的密钥也会不见。',
        'ko-KR': 'MCP 서버를 삭제하면 MCP 동기화가 켜져 있는 다른 컴퓨터에서도 삭제되고, 거기에 입력한 키도 사라집니다.',
        'es-ES': 'Al eliminar un servidor MCP, también se elimina de tus otros equipos que tengan activada la sincronización de MCP, junto con las claves que hayas introducido en ellos.',
        'fr-FR': 'Quand vous supprimez un serveur MCP, il est aussi supprimé de vos autres ordinateurs où la synchronisation MCP est activée, avec les clés que vous y avez saisies.',
        'de-DE': 'Wenn du einen MCP-Server löschst, wird er auch von deinen anderen Computern entfernt, auf denen die MCP-Synchronisierung eingeschaltet ist, zusammen mit den dort eingegebenen Schlüsseln.',
        'pt-BR': 'Quando você exclui um servidor MCP, ele também é removido dos seus outros computadores com a sincronização de MCP ligada, junto com as chaves preenchidas neles.',
        'ru-RU': 'Когда вы удаляете сервер MCP, он удаляется и с других ваших компьютеров, где включена синхронизация MCP, вместе с введёнными там ключами.',
        'vi-VN': 'Khi bạn xóa một máy chủ MCP, các máy tính khác của bạn đang bật đồng bộ MCP cũng gỡ máy chủ đó, và các khóa đã điền ở đó cũng mất.',
      },
      {
        'zh-TW': '請不要只靠遮蔽保護密碼；曾經出現在聊天裡的金鑰，建議換一把。',
        'en-US': 'Do not rely on this alone to protect passwords. If a key has ever appeared in a chat, we suggest replacing it.',
        'ja-JP': 'パスワードの保護をこの機能だけに頼らないでください。チャットに表示されたことのあるキーは、新しいものに替えることをおすすめします。',
        'zh-CN': '请不要只靠遮蔽保护密码；曾经出现在聊天里的密钥，建议换一把。',
        'ko-KR': '비밀번호 보호를 이 기능에만 맡기지 마세요. 채팅에 나타난 적이 있는 키는 새 키로 바꾸는 것이 좋습니다.',
        'es-ES': 'No dependas solo de esto para proteger tus contraseñas. Si una clave ha aparecido alguna vez en un chat, te recomendamos cambiarla.',
        'fr-FR': 'Ne comptez pas uniquement sur cette fonction pour protéger vos mots de passe. Si une clé est déjà apparue dans un chat, nous vous conseillons de la remplacer.',
        'de-DE': 'Verlass dich zum Schutz von Passwörtern nicht allein darauf. Schlüssel, die schon einmal in einem Chat zu sehen waren, solltest du ersetzen.',
        'pt-BR': 'Não dependa só disso para proteger suas senhas. Se uma chave já apareceu em um chat, recomendamos trocá-la.',
        'ru-RU': 'Не полагайтесь только на это для защиты паролей. Если ключ когда-либо появлялся в чате, советуем его заменить.',
        'vi-VN': 'Đừng chỉ dựa vào tính năng này để bảo vệ mật khẩu. Nếu một khóa từng xuất hiện trong cuộc trò chuyện, bạn nên thay khóa đó.',
      },
      {
        'zh-TW': '已知限制：如果出現「你的規則驗證不過」，請先不要按「立即簽署規則」，也先不要改規則、封鎖、解除封鎖或允許要求，否則原本的規則會被清空。請到 GitHub 回報。',
        'en-US': 'Known limitation: if you see “Your rules could not be verified”, do not press “Sign Rules Now”, and do not change rules, block, unblock or allow requests for now. Doing so clears your existing rules. Please report it on GitHub.',
        'ja-JP': '既知の制限：「ルールを検証できませんでした」と表示されたら、「今すぐルールに署名」を押さないでください。ルールの変更、ブロック、ブロック解除、リクエストの許可も、しばらく行わないでください。行うと、元のルールが消えてしまいます。GitHub でご報告ください。',
        'zh-CN': '已知限制：如果出现“你的规则验证不过”，请先不要按“立即签署规则”，也先不要改规则、封锁、解除封锁或允许请求，否则原本的规则会被清空。请到 GitHub 反馈。',
        'ko-KR': '알려진 제한: ‘규칙을 검증할 수 없어요’가 표시되면 ‘지금 규칙 서명’을 누르지 마세요. 규칙 변경, 차단, 차단 해제, 요청 허용도 당분간 하지 마세요. 그렇게 하면 기존 규칙이 지워집니다. GitHub에 알려 주세요.',
        'es-ES': 'Limitación conocida: si aparece «No se pudieron verificar tus reglas», no pulses «Firmar reglas ahora» y, por ahora, no cambies reglas, no bloquees ni desbloquees nada y no permitas solicitudes. Si lo haces, se borrarán las reglas que tenías. Avísanos en GitHub.',
        'fr-FR': 'Limite connue : si vous voyez « Impossible de vérifier vos règles », n’appuyez pas sur « Signer les règles maintenant » et, pour l’instant, ne modifiez pas les règles, ne bloquez ou débloquez rien et n’autorisez aucune demande. Sinon, vos règles existantes seront effacées. Merci de le signaler sur GitHub.',
        'de-DE': 'Bekannte Einschränkung: Wenn „Ihre Regeln konnten nicht überprüft werden“ erscheint, klicke nicht auf „Regeln jetzt signieren“. Ändere vorerst auch keine Regeln, blockiere nichts, hebe keine Blockierung auf und erlaube keine Anfragen. Sonst werden deine bisherigen Regeln gelöscht. Bitte melde es auf GitHub.',
        'pt-BR': 'Limitação conhecida: se aparecer “Não foi possível verificar suas regras”, não clique em “Assinar regras agora” e, por enquanto, não altere regras, não bloqueie nem desbloqueie nada e não permita solicitações. Caso contrário, suas regras atuais serão apagadas. Avise no GitHub.',
        'ru-RU': 'Известное ограничение: если появилось сообщение «Не удалось проверить ваши правила», не нажимайте «Подписать правила сейчас» и пока не меняйте правила, ничего не блокируйте и не разблокируйте и не разрешайте запросы. Иначе прежние правила будут стёрты. Сообщите об этом на GitHub.',
        'vi-VN': 'Hạn chế đã biết: nếu bạn thấy “Không xác minh được quy tắc của bạn”, đừng nhấn “Ký quy tắc ngay”, và tạm thời đừng sửa quy tắc, chặn, bỏ chặn hay cho phép yêu cầu. Nếu làm vậy, các quy tắc hiện có của bạn sẽ bị xóa. Vui lòng báo trên GitHub.',
      },
    ],
  },
  {
    version: '0.2.59',
    videos: [
      { url: 'https://youtu.be/CxF2T8AfAEA', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/yBnIxDDj4Fo', kind: 'shorts' },
    ],
    title: {
      'zh-TW': '帳號視窗改版、隱私與網路設定、分格忙碌時也能換模型',
      'en-US': 'A New Account Window, Privacy & Network Settings and Switching a Busy Pane’s Model',
      'ja-JP': 'アカウントウィンドウを刷新、プライバシーとネットワークの設定、作業中のペインでもモデルを切り替え',
      'zh-CN': '账号窗口改版、隐私与网络设置、分格忙碌时也能换模型',
      'ko-KR': '새로워진 계정 창, 개인정보 및 네트워크 설정, 작업 중인 창의 모델 전환',
      'es-ES': 'Una nueva ventana de cuenta, ajustes de privacidad y red, y cambiar el modelo de un panel ocupado',
      'fr-FR': 'Une nouvelle fenêtre de compte, des réglages de confidentialité et réseau, et changer le modèle d’un panneau occupé',
      'de-DE': 'Ein neues Kontofenster, Einstellungen für Datenschutz und Netzwerk und Modellwechsel in beschäftigten Bereichen',
      'pt-BR': 'Uma nova janela de conta, configurações de privacidade e rede e trocar o modelo de um painel ocupado',
      'ru-RU': 'Новое окно аккаунта, настройки конфиденциальности и сети, смена модели в занятой панели',
      'vi-VN': 'Cửa sổ tài khoản mới, cài đặt quyền riêng tư và mạng, đổi mô hình cho khung đang bận',
    },
    highlights: [
      {
        'zh-TW': '帳號視窗：分成總覽、電腦、手機、帳號與安全四頁；超過 30 天沒上線的電腦會標出來。0.2.59 不能移除電腦，電腦遺失或被偷時也不能用這個方法。需要協助請寫信到 navide.dev@gmail.com。不再使用的電腦，請在那台電腦上登出 Navide Cloud；它仍會留在電腦清單裡，並佔用名額。登出沒有傳到 Navide Cloud 時（例如沒有連上網路），Navide 會請你到另一台電腦移除這台電腦，但 0.2.59 沒有移除的按鈕。這台電腦已經登出，不能再用這個帳號收發訊息；它會繼續留在電腦清單，並佔用一個名額。目前沒有辦法自行移除。',
        'en-US': 'Account window: Overview, Computers, Phones and Account & security pages. Computers not seen for 30 days are marked. 0.2.59 cannot remove a computer, so this does not help with a lost or stolen computer either. For help, write to navide.dev@gmail.com. Sign out of Navide Cloud on a computer you no longer use; it stays in the computer list and still takes up a place. When signing out does not reach Navide Cloud, for example without a network connection, Navide asks you to remove that computer from another one, but 0.2.59 has no button for it. That computer is signed out and can no longer send or receive messages with this account; it stays in the list and takes up one place. There is currently no way to remove it yourself.',
        'ja-JP': 'アカウントウィンドウ：概要・コンピューター・スマートフォン・アカウントとセキュリティの 4 ページになりました。30 日間見かけないコンピューターには印が付きます。0.2.59 ではコンピューターを外せません。紛失・盗難時にもこの方法は使えません。お困りのときは navide.dev@gmail.com までメールでご連絡ください。使わなくなったコンピューターでは、そのコンピューターで Navide Cloud からサインアウトしてください。一覧には残り、台数の枠も使います。サインアウトが Navide Cloud に届かなかったとき（ネットワークにつながっていない場合など）は、別のコンピューターから外すよう案内しますが、0.2.59 にはそのボタンがありません。そのコンピューターはサインアウト済みで、このアカウントでメッセージを送受信することはできません。一覧には残り、1 台分の枠を使います。現在、自分で外す方法はありません。',
        'zh-CN': '账号窗口：分为总览、电脑、手机、账号与安全四页；超过 30 天没上线的电脑会标出来。0.2.59 不能移除电脑，电脑丢失或被盗时也不能用这个方法。需要协助请写信到 navide.dev@gmail.com。不再使用的电脑，请在那台电脑上退出登录 Navide Cloud；它仍会留在电脑列表里，并占用名额。退出登录没有传到 Navide Cloud 时（例如没有连上网络），Navide 会请你到另一台电脑移除这台电脑，但 0.2.59 没有移除的按钮。这台电脑已经退出登录，不能再用这个账号收发消息；它会继续留在电脑列表，并占用一个名额。目前没有办法自行移除。',
        'ko-KR': '계정 창: 개요, 컴퓨터, 휴대폰, 계정 및 보안의 네 페이지로 나뉩니다. 30일 동안 보이지 않은 컴퓨터는 표시됩니다. 0.2.59에서는 컴퓨터를 제거할 수 없으며, 분실하거나 도난당했을 때도 이 방법을 쓸 수 없습니다. 도움이 필요하면 navide.dev@gmail.com으로 메일을 보내 주세요. 더 이상 쓰지 않는 컴퓨터는 그 컴퓨터에서 Navide Cloud에서 로그아웃하세요. 컴퓨터 목록에는 계속 남아 자리를 차지합니다. 로그아웃이 Navide Cloud에 닿지 않으면(예: 네트워크에 연결되지 않은 경우) 다른 컴퓨터에서 이 컴퓨터를 제거하라고 안내하지만, 0.2.59에는 제거 버튼이 없습니다. 이 컴퓨터는 이미 로그아웃되어 이 계정으로 메시지를 주고받을 수 없습니다. 컴퓨터 목록에는 계속 남아 한 자리를 차지합니다. 현재는 직접 제거할 방법이 없습니다.',
        'es-ES': 'Ventana de cuenta: páginas Resumen, Equipos, Teléfonos y Cuenta y seguridad. Los ordenadores que no se ven desde hace 30 días quedan marcados. En 0.2.59 no se puede quitar un ordenador, así que esto tampoco sirve si se pierde o lo roban. Si necesitas ayuda, escribe a navide.dev@gmail.com. En un ordenador que ya no uses, cierra la sesión de Navide Cloud; seguirá en la lista de ordenadores y ocupará una plaza. Si el cierre de sesión no llega a Navide Cloud, por ejemplo sin conexión a la red, Navide te pide que quites ese ordenador desde otro, pero 0.2.59 no tiene el botón para hacerlo. Ese ordenador ya tiene la sesión cerrada y no puede enviar ni recibir mensajes con esta cuenta; sigue en la lista y ocupa una plaza. Por ahora no puedes quitarlo tú.',
        'fr-FR': 'Fenêtre de compte : pages Vue d’ensemble, Ordinateurs, Téléphones et Compte et sécurité. Les ordinateurs absents depuis 30 jours sont signalés. La version 0.2.59 ne permet pas de retirer un ordinateur, y compris s’il est perdu ou volé. Pour obtenir de l’aide, écrivez à navide.dev@gmail.com. Sur un ordinateur que vous n’utilisez plus, déconnectez-vous de Navide Cloud ; il reste dans la liste des ordinateurs et occupe toujours une place. Si la déconnexion n’atteint pas Navide Cloud, par exemple sans connexion réseau, Navide vous demande de retirer cet ordinateur depuis un autre, mais la version 0.2.59 n’a pas de bouton pour cela. Cet ordinateur est déconnecté et ne peut plus envoyer ni recevoir de messages avec ce compte ; il reste dans la liste et occupe une place. Pour l’instant, vous ne pouvez pas le retirer vous-même.',
        'de-DE': 'Kontofenster: Seiten Übersicht, Computer, Smartphones sowie Konto und Sicherheit. Computer, die 30 Tage nicht gesehen wurden, sind markiert. In 0.2.59 lässt sich ein Computer nicht entfernen, auch nicht, wenn er verloren oder gestohlen wurde. Wenn du Hilfe brauchst, schreib an navide.dev@gmail.com. Melde dich auf einem Computer, den du nicht mehr benutzt, von Navide Cloud ab; er bleibt in der Computerliste und belegt weiterhin einen Platz. Erreicht eine Abmeldung Navide Cloud nicht, zum Beispiel ohne Netzwerkverbindung, bittet Navide dich, den Computer von einem anderen aus zu entfernen, aber 0.2.59 hat dafür keine Schaltfläche. Der Computer ist abgemeldet und kann mit diesem Konto keine Nachrichten mehr senden oder empfangen; er bleibt in der Liste und belegt einen Platz. Selbst entfernen kannst du ihn derzeit nicht.',
        'pt-BR': 'Janela de conta: páginas Visão geral, Computadores, Celulares e Conta e segurança. Computadores não vistos há 30 dias ficam marcados. Na 0.2.59 não é possível remover um computador, nem se ele for perdido ou roubado. Se precisar de ajuda, escreva para navide.dev@gmail.com. Em um computador que você não usa mais, saia do Navide Cloud; ele continua na lista de computadores e ocupa uma vaga. Se a saída não chegar ao Navide Cloud, por exemplo sem conexão de rede, o Navide pede para remover esse computador a partir de outro, mas a 0.2.59 não tem o botão para isso. Esse computador já saiu da conta e não pode mais enviar nem receber mensagens com ela; ele continua na lista e ocupa uma vaga. No momento, não há como removê-lo por conta própria.',
        'ru-RU': 'Окно аккаунта: страницы «Обзор», «Компьютеры», «Телефоны» и «Аккаунт и безопасность». Компьютеры, которых не было видно 30 дней, отмечаются. В 0.2.59 удалить компьютер нельзя, в том числе потерянный или украденный. Если нужна помощь, напишите на navide.dev@gmail.com. На компьютере, которым вы больше не пользуетесь, выйдите из Navide Cloud; он останется в списке компьютеров и будет занимать место. Если выход не дошёл до Navide Cloud, например без подключения к сети, Navide попросит удалить этот компьютер с другого, но в 0.2.59 такой кнопки нет. На этом компьютере выход уже выполнен, и он больше не может отправлять и получать сообщения с этим аккаунтом; он остаётся в списке и занимает одно место. Самостоятельно удалить его сейчас нельзя.',
        'vi-VN': 'Cửa sổ tài khoản: các trang Tổng quan, Máy tính, Điện thoại, Tài khoản và bảo mật. Máy tính không thấy hoạt động 30 ngày sẽ được đánh dấu. Bản 0.2.59 không thể gỡ máy tính, kể cả khi máy bị mất hoặc bị đánh cắp. Nếu cần trợ giúp, hãy viết thư tới navide.dev@gmail.com. Với máy tính không còn dùng, hãy đăng xuất Navide Cloud trên chính máy đó; máy vẫn nằm trong danh sách và vẫn chiếm một chỗ. Khi việc đăng xuất không tới được Navide Cloud, ví dụ khi không có kết nối mạng, Navide sẽ yêu cầu bạn gỡ máy này từ một máy khác, nhưng bản 0.2.59 không có nút để gỡ. Máy này đã đăng xuất và không thể gửi hay nhận tin nhắn bằng tài khoản này nữa; máy vẫn nằm trong danh sách và chiếm một chỗ. Hiện chưa có cách tự gỡ máy.',
      },
      {
        'zh-TW': '隱私與網路：「設定 → 系統 → 隱私與網路」新增匿名使用統計和當機回報，預設都關閉，你同意後才會傳送。開啟前會先顯示使用統計要傳的完整內容。當機回報開啟前，看到的是範例。使用統計和當機回報，你打開後會送到 Navide 的伺服器位址，但接收服務沒有啟用；「刪除已送出的資料」因此不會完成。自動檢查更新和 Navide 市集信任狀態刷新也能在這裡關閉。',
        'en-US': 'Privacy & network: Settings → System → Privacy & network adds anonymous usage statistics and crash reports, both off by default and sent only after you agree. Before you turn on usage statistics, you see exactly what will be sent. Before you turn on crash reports, you see an example. Once you turn them on, usage statistics and crash reports are sent to Navide’s server address, but the receiving service is not running; Delete Sent Data therefore does not complete. Automatic update checks and the Navide Marketplace trust refresh can be turned off here too.',
        'ja-JP': 'プライバシーとネットワーク：「設定 → システム → プライバシーとネットワーク」に匿名の利用統計とクラッシュレポートが加わりました。どちらも既定でオフで、同意したときだけ送信されます。利用統計は、オンにする前に送信内容をそのまま確認できます。クラッシュレポートは、オンにする前は例が表示されます。オンにすると、利用統計とクラッシュレポートは Navide のサーバーのアドレスに送信されますが、受信するサービスは動いていません。そのため「送信済みのデータを削除」は完了しません。更新の自動確認と Navide マーケットプレイスの信頼状態の更新もここでオフにできます。',
        'zh-CN': '隐私与网络：“设置 → 系统 → 隐私与网络”新增匿名使用统计和崩溃报告，默认都关闭，你同意后才会发送。开启前会先显示使用统计要发送的完整内容。崩溃报告开启前，看到的是示例。使用统计和崩溃报告，你打开后会发送到 Navide 的服务器地址，但接收服务没有启用；“删除已发送的数据”因此不会完成。自动检查更新和 Navide 市场信任状态刷新也能在这里关闭。',
        'ko-KR': '개인정보 및 네트워크: 설정 → 시스템 → 개인정보 및 네트워크에 익명 사용 통계와 충돌 보고서가 추가되었습니다. 둘 다 기본으로 꺼져 있고 동의한 뒤에만 전송됩니다. 사용 통계는 켜기 전에 보낼 내용을 그대로 볼 수 있습니다. 충돌 보고서는 켜기 전에는 예시가 보입니다. 켜면 사용 통계와 충돌 보고서가 Navide 서버 주소로 전송되지만, 받는 서비스가 켜져 있지 않습니다. 그래서 ‘보낸 데이터 삭제’는 완료되지 않습니다. 자동 업데이트 확인과 Navide 마켓플레이스 신뢰 상태 새로 고침도 여기서 끌 수 있습니다.',
        'es-ES': 'Privacidad y red: Ajustes → Sistema → Privacidad y red añade estadísticas de uso anónimas e informes de fallos, ambos desactivados por defecto y enviados solo si aceptas. Antes de activar las estadísticas de uso, ves exactamente qué se enviará. Antes de activar los informes de fallos, ves un ejemplo. Al activarlos, las estadísticas de uso y los informes de fallos se envían a la dirección del servidor de Navide, pero el servicio que los recibe no está en marcha; por eso «Eliminar Datos Enviados» no se completa. Aquí también puedes desactivar la búsqueda automática de actualizaciones y la actualización de confianza de Navide Marketplace.',
        'fr-FR': 'Confidentialité et réseau : Paramètres → Système → Confidentialité et réseau ajoute des statistiques d’utilisation anonymes et des rapports de plantage, désactivés par défaut et envoyés seulement avec votre accord. Avant d’activer les statistiques d’utilisation, vous voyez exactement ce qui sera envoyé. Avant d’activer les rapports de plantage, vous voyez un exemple. Une fois activés, les statistiques d’utilisation et les rapports de plantage sont envoyés à l’adresse du serveur de Navide, mais le service de réception n’est pas en marche ; « Supprimer les Données Envoyées » n’aboutit donc pas. La recherche automatique de mises à jour et l’actualisation de la confiance Navide Marketplace se désactivent aussi ici.',
        'de-DE': 'Datenschutz & Netzwerk: Unter Einstellungen → System → Datenschutz & Netzwerk gibt es anonyme Nutzungsstatistiken und Absturzberichte, beide standardmäßig aus und nur nach deiner Zustimmung gesendet. Bevor du die Nutzungsstatistiken einschaltest, siehst du genau, was gesendet wird. Bevor du Absturzberichte einschaltest, siehst du ein Beispiel. Nach dem Einschalten werden Nutzungsstatistiken und Absturzberichte an die Serveradresse von Navide gesendet, aber der Empfangsdienst läuft nicht; „Gesendete Daten Löschen“ wird deshalb nicht abgeschlossen. Die automatische Update-Prüfung und „Navide Marketplace: Vertrauensstatus aktualisieren“ lassen sich hier ebenfalls ausschalten.',
        'pt-BR': 'Privacidade e rede: Configurações → Sistema → Privacidade e rede traz estatísticas de uso anônimas e relatórios de falhas, ambos desligados por padrão e enviados só depois que você concordar. Antes de ligar as estatísticas de uso, você vê exatamente o que será enviado. Antes de ligar os relatórios de falhas, você vê um exemplo. Depois de ligados, as estatísticas de uso e os relatórios de falhas são enviados ao endereço do servidor do Navide, mas o serviço que os recebe não está ativo; por isso, “Excluir Dados Enviados” não é concluído. A verificação automática de atualizações e a atualização de confiança do Navide Marketplace também podem ser desligadas aqui.',
        'ru-RU': 'Конфиденциальность и сеть: в «Настройки → Система → Конфиденциальность и сеть» появились анонимная статистика использования и отчёты о сбоях. Обе выключены по умолчанию и отправляются только с вашего согласия. Перед включением статистики использования видно, что именно будет отправлено. Перед включением отчётов о сбоях показывается пример. После включения статистика использования и отчёты о сбоях отправляются на адрес сервера Navide, но служба приёма не запущена; поэтому «Удалить Отправленные Данные» не завершается. Здесь же можно выключить автоматическую проверку обновлений и обновление доверия Navide Marketplace.',
        'vi-VN': 'Quyền riêng tư và mạng: Cài đặt → Hệ thống → Quyền riêng tư và mạng có thêm thống kê sử dụng ẩn danh và báo cáo sự cố, cả hai mặc định tắt và chỉ gửi khi bạn đồng ý. Trước khi bật thống kê sử dụng, bạn xem được đúng nội dung sẽ gửi. Trước khi bật báo cáo sự cố, bạn sẽ thấy ví dụ. Khi bạn bật, thống kê sử dụng và báo cáo sự cố được gửi tới địa chỉ máy chủ của Navide, nhưng dịch vụ nhận không hoạt động; vì vậy “Xóa Dữ Liệu Đã Gửi” sẽ không hoàn tất. Kiểm tra cập nhật tự động và làm mới trạng thái tin cậy của Navide Marketplace cũng có thể tắt tại đây.',
      },
      {
        'zh-TW': '換模型和排程：分格忙碌時也能選新模型，這一輪結束後自動換上，換之前可以取消。排程因為模型額度用完而沒做完時，會通知你，知道重置時間的話也會寫上，之後照原本的時間繼續跑。雙擊視窗頂端的名稱就能幫視窗命名，名字顯示在路徑上方。',
        'en-US': 'Models and schedules: pick a model for a busy pane and it switches when the current turn ends, and you can cancel it before then. When a scheduled job stops because a model quota is used up, Navide tells you, with the reset time when it is known, and the schedule keeps its usual times. Double-click the name at the top of a window to name the window; the name shows above its path.',
        'ja-JP': 'モデルとスケジュール：作業中のペインでもモデルを選べ、今のターンが終わると切り替わります。それまでは取り消せます。モデルの利用枠が尽きてスケジュールのジョブが終わらなかったときは、お知らせし、リセット時刻がわかる場合はそれも伝えます。その後もいつもの時刻どおりに実行します。ウィンドウ上部の名前をダブルクリックすると、そのウィンドウに名前を付けられます。名前はパスの上に表示されます。',
        'zh-CN': '换模型和计划任务：分格忙碌时也能选新模型，这一轮结束后自动换上，换之前可以取消。计划任务因为模型额度用完而没做完时，会通知你，知道重置时间的话也会写上，之后按原来的时间继续运行。双击窗口顶部的名称就能给窗口命名，名字显示在路径上方。',
        'ko-KR': '모델과 예약 작업: 작업 중인 창에서도 모델을 고를 수 있으며, 현재 차례가 끝나면 바뀌고 그 전까지는 취소할 수 있습니다. 모델 한도가 소진되어 예약 작업이 끝나지 못하면 알려 주고, 재설정 시각을 아는 경우 함께 알려 줍니다. 이후에도 원래 시간대로 실행합니다. 창 위쪽의 이름을 더블클릭하면 창 이름을 정할 수 있으며, 이름은 경로 위에 표시됩니다.',
        'es-ES': 'Modelos y tareas programadas: elige un modelo para un panel ocupado y cambia cuando termina el turno actual; hasta entonces puedes cancelarlo. Si una tarea programada se detiene porque se agotó la cuota de un modelo, Navide te avisa, con la hora de restablecimiento si se conoce, y la programación mantiene sus horas. Haz doble clic en el nombre de la parte superior de una ventana para ponerle nombre; aparece encima de su ruta.',
        'fr-FR': 'Modèles et tâches planifiées : choisissez un modèle pour un panneau occupé, il change à la fin du tour en cours, et vous pouvez annuler d’ici là. Quand une tâche planifiée s’arrête parce que le quota d’un modèle est épuisé, Navide vous prévient, avec l’heure de réinitialisation si elle est connue, et la planification garde ses horaires. Double-cliquez sur le nom en haut d’une fenêtre pour la nommer. Le nom s’affiche au-dessus de son chemin.',
        'de-DE': 'Modelle und Zeitpläne: Wähle ein Modell für einen beschäftigten Bereich, und es wechselt, wenn der aktuelle Durchgang endet; bis dahin kannst du abbrechen. Stoppt ein geplanter Auftrag, weil ein Modellkontingent aufgebraucht ist, sagt Navide dir Bescheid, mit dem Zeitpunkt der Zurücksetzung, falls er bekannt ist, und der Zeitplan behält seine Zeiten. Doppelklicke auf den Namen oben in einem Fenster, um das Fenster zu benennen; der Name steht über seinem Pfad.',
        'pt-BR': 'Modelos e agendamentos: escolha um modelo para um painel ocupado e ele troca quando o turno atual terminar; até lá dá para cancelar. Quando uma tarefa agendada para porque a cota de um modelo acabou, o Navide avisa você, com o horário de renovação quando ele é conhecido, e o agendamento mantém os horários. Clique duas vezes no nome no topo de uma janela para dar um nome a ela; o nome aparece acima do caminho.',
        'ru-RU': 'Модели и расписание: модель для занятой панели можно выбрать сразу, и она сменится, когда закончится текущий ход; до этого смену можно отменить. Если задание по расписанию остановилось из-за исчерпанной квоты модели, Navide сообщит об этом и укажет время обновления, если оно известно, а расписание сохранит своё время. Дважды щёлкните имя вверху окна, чтобы назвать окно; имя показывается над его путём.',
        'vi-VN': 'Mô hình và lịch chạy: chọn mô hình cho khung đang bận và nó sẽ đổi khi lượt hiện tại kết thúc; trước đó bạn có thể hủy. Khi một việc theo lịch dừng vì hết hạn mức mô hình, Navide sẽ báo cho bạn, kèm thời điểm đặt lại nếu biết, và lịch vẫn giữ giờ chạy như cũ. Nhấp đúp vào tên ở đầu cửa sổ để đặt tên cho cửa sổ; tên hiện phía trên đường dẫn.',
      },
      {
        'zh-TW': 'Navide 外掛：外掛要代替 AI 在這台電腦上動作前，可以先跳出確認卡請你同意，卡片只出現在 Navide 視窗、不會出現在聊天裡。有「群組對話」權限的外掛可以建立並主持自己的群組頻道，把分格加進去之前會先問你。外掛在群組頻道裡說的話會標上外掛名稱。',
        'en-US': 'Navide plugins: before a plugin acts on this computer for an agent, it can ask you on a confirmation card that appears only in Navide’s window, never in a chat. A plugin with the Group chats permission can create and moderate its own group chats, and asks you before it adds panes to one. Lines a plugin writes in a group chat carry its name.',
        'ja-JP': 'Navide プラグイン：プラグインがエージェントの代わりにこのコンピューターで操作する前に、確認カードであなたの同意を求められます。カードは Navide のウィンドウにだけ表示され、チャットには出ません。「グループチャット」権限を持つプラグインは自分のグループチャットを作成・進行でき、ペインを加える前にあなたに確認します。グループチャットでプラグインが書いた発言には、そのプラグイン名が付きます。',
        'zh-CN': 'Navide 插件：插件要代替 AI 在这台电脑上操作前，可以先弹出确认卡请你同意，卡片只出现在 Navide 窗口、不会出现在聊天里。有“群组对话”权限的插件可以创建并主持自己的群组频道，把分格加进去之前会先问你。插件在群组频道里说的话会标上插件名称。',
        'ko-KR': 'Navide 플러그인: 플러그인이 에이전트 대신 이 컴퓨터에서 작업하기 전에 확인 카드로 동의를 구할 수 있으며, 이 카드는 Navide 창에만 나타나고 채팅에는 나오지 않습니다. 그룹 채팅 권한이 있는 플러그인은 자신의 그룹 채팅을 만들고 진행할 수 있으며, 창을 추가하기 전에 먼저 묻습니다. 그룹 채팅에서 플러그인이 쓴 글에는 플러그인 이름이 표시됩니다.',
        'es-ES': 'Plugins de Navide: antes de que un plugin actúe en este ordenador por un agent, puede pedirte permiso en una tarjeta de confirmación que solo aparece en la ventana de Navide, nunca en un chat. Un plugin con el permiso Chats de grupo puede crear y moderar sus propios chats de grupo, y te pregunta antes de añadir paneles. Lo que un plugin escribe en un chat de grupo lleva su nombre.',
        'fr-FR': 'Plugins Navide : avant qu’un plugin agisse sur cet ordinateur pour un agent, il peut vous demander votre accord sur une carte de confirmation qui n’apparaît que dans la fenêtre de Navide, jamais dans une discussion. Un plugin doté de l’autorisation Discussions de groupe peut créer et animer ses propres discussions de groupe, et vous demande avant d’y ajouter des panneaux. Ce qu’un plugin écrit dans une discussion de groupe porte son nom.',
        'de-DE': 'Navide-Plugins: Bevor ein Plugin für einen Agent auf diesem Computer handelt, kann es dich auf einer Bestätigungskarte fragen, die nur in Navides Fenster erscheint, nie in einem Chat. Ein Plugin mit der Berechtigung Gruppenchats kann eigene Gruppenchats anlegen und moderieren und fragt dich, bevor es Bereiche hinzufügt. Was ein Plugin in einem Gruppenchat schreibt, trägt seinen Namen.',
        'pt-BR': 'Plugins do Navide: antes de um plugin agir neste computador por um agent, ele pode pedir sua confirmação em um cartão que aparece só na janela do Navide, nunca em um chat. Um plugin com a permissão Chats em grupo pode criar e moderar os próprios chats em grupo e pergunta antes de adicionar painéis. O que um plugin escreve em um chat em grupo leva o nome dele.',
        'ru-RU': 'Плагины Navide: прежде чем плагин выполнит действие на этом компьютере по просьбе агента, он может запросить ваше согласие на карточке подтверждения, которая появляется только в окне Navide и никогда в чате. Плагин с разрешением «Групповые чаты» может создавать и вести свои групповые чаты и спрашивает вас, прежде чем добавить в них панели. Сообщения плагина в групповом чате подписаны его именем.',
        'vi-VN': 'Plugin Navide: trước khi plugin thay agent thao tác trên máy tính này, nó có thể hỏi bạn qua thẻ xác nhận chỉ hiện trong cửa sổ Navide, không bao giờ trong chat. Plugin có quyền Trò chuyện nhóm có thể tạo và điều phối các cuộc trò chuyện nhóm của riêng nó, và hỏi bạn trước khi thêm khung vào. Những gì plugin viết trong trò chuyện nhóm sẽ ghi tên plugin đó.',
      },
      {
        'zh-TW': '更穩定：聊天軟體與分格之間的訊息不會再卡在排隊中、要重新載入視窗才送出。自動換帳號時，額度用完的帳號上的分格會移到其他帳號，不再整個停下；固定在用完帳號上的分格，也不會再讓其他分格搬離還有額度的帳號。Claude Code 分格真的停在額度上限時，聊天才會收到「額度用完」，同一次只說一次。在 Mac 上安裝其他版本時，只存在雲端的專案會自動略過並列在設定裡；任何平台上，某個專案備份失敗時都可以選擇略過它繼續。重新啟動後，Telegram 已處理過的訊息不會再處理一次。',
        'en-US': 'More dependable: messages between chats and panes no longer wait in the queue until the window is reloaded. Automatic account switching moves panes off a spent account instead of stopping, and panes fixed to spent accounts no longer move the rest off an account that still has quota. A chat hears that a Claude Code pane is out of quota only while it is stopped at the limit, once per limit. On a Mac, installing another version skips projects that exist only in the cloud and lists them in Settings; on any platform, when a project cannot be backed up, you can choose to skip it and continue. After a restart, Telegram messages already handled are not handled again.',
        'ja-JP': 'より安定して：チャットとペインの間のメッセージが、ウィンドウを再読み込みするまで送信待ちのまま止まることはなくなりました。アカウントの自動切り替えでは、利用枠が尽きたアカウントのペインを止めずに別のアカウントへ移し、利用枠が尽きたアカウントに固定されたペインのせいで、ほかのペインがまだ使えるアカウントから移されることもなくなりました。チャットへの利用枠切れの通知は、Claude Code のペインが実際に上限で止まっているときだけ、1 回につき 1 度だけ届きます。Mac で別のバージョンをインストールするとき、クラウドにしかないプロジェクトは自動で除外され、設定に一覧表示されます。どのプラットフォームでも、バックアップできないプロジェクトがあるときは、それを除いて続けることができます。再起動後、処理済みの Telegram メッセージを再び処理することはありません。',
        'zh-CN': '更稳定：聊天软件与分格之间的消息不会再卡在排队中、要重新加载窗口才发出。自动切换账号时，额度用完的账号上的分格会移到其他账号，不再整个停下；固定在用完账号上的分格，也不会再让其他分格搬离还有额度的账号。Claude Code 分格真的停在额度上限时，聊天才会收到“额度用完”，同一次只说一次。在 Mac 上安装其他版本时，只存在云端的项目会自动跳过并列在设置里；任何平台上，某个项目备份失败时都可以选择跳过它继续。重新启动后，Telegram 已处理过的消息不会再处理一次。',
        'ko-KR': '더 안정적으로: 채팅과 창 사이의 메시지가 창을 다시 불러올 때까지 대기열에 머무는 일이 없어졌습니다. 자동 계정 전환은 한도가 소진된 계정의 창을 멈추지 않고 다른 계정으로 옮기며, 소진된 계정에 고정된 창 때문에 다른 창이 아직 한도가 남은 계정에서 옮겨지지도 않습니다. 채팅에는 Claude Code 창이 실제로 한도에서 멈춰 있을 때만, 한 번의 한도에 한 번만 알립니다. Mac에서 다른 버전을 설치할 때 클라우드에만 있는 프로젝트는 자동으로 건너뛰고 설정에 표시됩니다. 모든 플랫폼에서 프로젝트를 백업하지 못하면 그 프로젝트를 건너뛰고 계속할 수 있습니다. 다시 시작한 뒤에도 이미 처리한 Telegram 메시지를 다시 처리하지 않습니다.',
        'es-ES': 'Más fiable: los mensajes entre los chats y los paneles ya no se quedan en cola hasta recargar la ventana. El cambio automático de cuenta mueve los paneles de una cuenta agotada en lugar de detenerse, y los paneles fijados a cuentas agotadas ya no hacen que los demás dejen una cuenta que aún tiene cuota. Un chat se entera de que un panel de Claude Code se quedó sin cuota solo mientras está detenido en el límite, una vez por límite. En un Mac, al instalar otra versión se omiten los proyectos que solo están en la nube y se muestran en Ajustes; en cualquier plataforma, si no se puede hacer la copia de seguridad de un proyecto, puedes omitirlo y continuar. Tras reiniciar, los mensajes de Telegram ya atendidos no se atienden otra vez.',
        'fr-FR': 'Plus fiable : les messages entre les discussions et les panneaux ne restent plus en file d’attente jusqu’au rechargement de la fenêtre. Le changement automatique de compte déplace les panneaux d’un compte épuisé au lieu de s’arrêter, et des panneaux fixés sur des comptes épuisés ne font plus quitter aux autres un compte qui a encore du quota. Une discussion apprend qu’un panneau Claude Code n’a plus de quota seulement tant qu’il est arrêté sur la limite, une fois par limite. Sur Mac, l’installation d’une autre version ignore les projets qui n’existent que dans le cloud et les liste dans les réglages ; sur toutes les plateformes, si un projet ne peut pas être sauvegardé, vous pouvez choisir de l’ignorer et de continuer. Après un redémarrage, les messages Telegram déjà traités ne le sont pas une seconde fois.',
        'de-DE': 'Zuverlässiger: Nachrichten zwischen Chats und Bereichen bleiben nicht mehr in der Warteschlange, bis das Fenster neu geladen wird. Der automatische Kontowechsel verschiebt Bereiche von einem aufgebrauchten Konto, statt anzuhalten, und Bereiche, die an aufgebrauchte Konten gebunden sind, lassen die übrigen nicht mehr ein Konto mit verbleibendem Kontingent verlassen. Ein Chat erfährt nur dann, dass ein Claude-Code-Bereich kein Kontingent mehr hat, wenn er am Limit steht, und nur einmal pro Limit. Auf dem Mac werden beim Installieren einer anderen Version Projekte, die nur in der Cloud liegen, übersprungen und in den Einstellungen aufgelistet; auf jeder Plattform kannst du ein Projekt, das sich nicht sichern lässt, überspringen und fortfahren. Nach einem Neustart werden bereits bearbeitete Telegram-Nachrichten nicht erneut bearbeitet.',
        'pt-BR': 'Mais confiável: as mensagens entre chats e painéis não ficam mais na fila até a janela ser recarregada. A troca automática de conta move os painéis de uma conta esgotada em vez de parar, e painéis fixos em contas esgotadas não fazem mais os outros saírem de uma conta que ainda tem cota. Um chat só é avisado de que um painel do Claude Code ficou sem cota enquanto ele está parado no limite, uma vez por limite. No Mac, ao instalar outra versão, projetos que existem só na nuvem são ignorados e listados nas Configurações; em qualquer plataforma, quando não é possível fazer o backup de um projeto, você pode ignorá-lo e continuar. Depois de reiniciar, mensagens do Telegram já tratadas não são tratadas de novo.',
        'ru-RU': 'Надёжнее: сообщения между чатами и панелями больше не застревают в очереди до перезагрузки окна. Автоматическая смена аккаунта переносит панели с исчерпанного аккаунта вместо остановки, а панели, закреплённые за исчерпанными аккаунтами, больше не заставляют остальные уходить с аккаунта, где квота ещё есть. Чат узнаёт, что у панели Claude Code закончилась квота, только пока она остановлена на лимите, и один раз за лимит. На Mac при установке другой версии проекты, которые есть только в облаке, пропускаются и перечисляются в настройках; на любой платформе, если не удаётся создать резервную копию проекта, его можно пропустить и продолжить. После перезапуска уже обработанные сообщения Telegram не обрабатываются повторно.',
        'vi-VN': 'Ổn định hơn: tin nhắn giữa chat và các khung không còn nằm chờ trong hàng đợi cho đến khi tải lại cửa sổ. Tự động đổi tài khoản sẽ chuyển các khung khỏi tài khoản đã hết hạn mức thay vì dừng lại, và các khung cố định ở tài khoản đã hết không còn khiến các khung khác rời khỏi tài khoản vẫn còn hạn mức. Chat chỉ được báo khung Claude Code hết hạn mức khi khung thật sự dừng ở giới hạn, mỗi lần giới hạn chỉ báo một lần. Trên Mac, khi cài phiên bản khác, các dự án chỉ có trên đám mây sẽ được bỏ qua và liệt kê trong Cài đặt; trên mọi nền tảng, khi không thể sao lưu một dự án, bạn có thể chọn bỏ qua dự án đó và tiếp tục. Sau khi khởi động lại, tin nhắn Telegram đã xử lý sẽ không bị xử lý lần nữa.',
      },
      {
        'zh-TW': '已知限制：Windows 安裝檔仍未簽章；在 ARM 版 Windows 上，已經裝在 Program Files (x86) 的 Navide 更新後會留在原來的資料夾。',
        'en-US': 'Known limitations: Windows installers are still unsigned. On Windows on ARM, an existing installation in Program Files (x86) stays in that folder when it updates.',
        'ja-JP': '既知の制限：Windows のインストーラーはまだ署名されていません。ARM 版 Windows で Program Files (x86) にインストール済みの Navide は、更新後も同じフォルダーに残ります。',
        'zh-CN': '已知限制：Windows 安装包仍未签名；在 ARM 版 Windows 上，已经装在 Program Files (x86) 的 Navide 更新后会留在原来的文件夹。',
        'ko-KR': '알려진 제한: Windows 설치 파일은 아직 서명되지 않았습니다. ARM용 Windows에서 Program Files (x86)에 이미 설치된 Navide는 업데이트 후에도 그 폴더에 남습니다.',
        'es-ES': 'Limitaciones conocidas: los instaladores de Windows siguen sin firmar. En Windows on ARM, una instalación existente en Program Files (x86) se queda en esa carpeta al actualizarse.',
        'fr-FR': 'Limites connues : les installateurs Windows ne sont toujours pas signés. Sous Windows on ARM, une installation existante dans Program Files (x86) reste dans ce dossier lors de la mise à jour.',
        'de-DE': 'Bekannte Einschränkungen: Die Windows-Installer sind weiterhin nicht signiert. Unter Windows on ARM bleibt eine bestehende Installation in Program Files (x86) bei Updates in diesem Ordner.',
        'pt-BR': 'Limitações conhecidas: os instaladores do Windows ainda não são assinados. No Windows on ARM, uma instalação existente em Program Files (x86) continua nessa pasta ao ser atualizada.',
        'ru-RU': 'Известные ограничения: установщики для Windows по-прежнему не подписаны. В Windows on ARM уже установленный в Program Files (x86) Navide при обновлении остаётся в этой папке.',
        'vi-VN': 'Hạn chế đã biết: bộ cài Windows vẫn chưa được ký. Trên Windows on ARM, bản đã cài trong Program Files (x86) vẫn ở thư mục đó khi cập nhật.',
      },
    ],
  },
  {
    version: '0.2.58',
    videos: [
      { url: 'https://youtu.be/cLuZnv9nx3E', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/QCTshHewAzo', kind: 'shorts' },
    ],
    title: {
      'zh-TW': '已存帳密交給 Navide 保管、美化檢視變成一段對話、群組頻道接上 Telegram',
      'en-US': 'Saved Sign-ins Kept by Navide, the Formatted View as One Conversation and Group Chats in Telegram',
      'ja-JP': 'ログイン情報は Navide が保管、整形ビューがひとつの会話に、グループチャットを Telegram へ',
      'zh-CN': '已存账号密码交给 Navide 保管、美化视图变成一段对话、群组频道接上 Telegram',
      'ko-KR': 'Navide가 보관하는 로그인 정보, 하나의 대화가 된 서식 보기, Telegram으로 이어지는 그룹 채팅',
      'es-ES': 'Inicios de sesión guardados por Navide, la vista formateada como una sola conversación y chats de grupo en Telegram',
      'fr-FR': 'Des identifiants gardés par Navide, la vue mise en forme en une seule conversation et les discussions de groupe dans Telegram',
      'de-DE': 'Anmeldungen bei Navide gesichert, die formatierte Ansicht als ein Gespräch und Gruppenchats in Telegram',
      'pt-BR': 'Logins guardados pelo Navide, a visualização formatada como uma só conversa e chats em grupo no Telegram',
      'ru-RU': 'Входы хранит Navide, оформленный вид стал одним разговором, групповые чаты в Telegram',
      'vi-VN': 'Navide giữ thông tin đăng nhập, chế độ định dạng thành một cuộc trò chuyện và trò chuyện nhóm trên Telegram',
    },
    highlights: [
      {
        'zh-TW': '已存帳密：密碼在 Navide 自己的視窗輸入，由 Navide 填進 Navide Browser；AI 拿不到密碼，每次填入都要你核准，並用 Touch ID 或 Windows Hello 確認。每筆可設「一般」或「高風險」，高風險只能在電腦上核准。在「設定 → 帳號與代理 → 已存帳密」新增、編輯、篩選或刪除。',
        'en-US': 'Saved sign-ins: you type a password in Navide’s own dialog and Navide fills it into Navide Browser. Agents never see the password, and each fill needs your approval with Touch ID or Windows Hello. Mark a sign-in Normal or High risk; a High-risk one can only be approved on the computer. Add, edit, filter or delete them in Settings → Accounts & Agents → Saved sign-ins.',
        'ja-JP': '保存したログイン情報：パスワードは Navide 自身のダイアログで入力し、Navide が Navide Browser に入力します。エージェントにパスワードは渡らず、入力のたびにあなたの承認と Touch ID または Windows Hello が必要です。1 件ごとに「標準」か「高リスク」を選べ、高リスクはパソコンでしか承認できません。「設定 → アカウントとエージェント → 保存したログイン情報」で追加・編集・絞り込み・削除できます。',
        'zh-CN': '已存账号密码：密码在 Navide 自己的窗口输入，由 Navide 填进 Navide Browser；AI 拿不到密码，每次填入都要你批准，并用 Touch ID 或 Windows Hello 确认。每条可设为“一般”或“高风险”，高风险只能在电脑上批准。在“设置 → 账号与代理 → 已存账号密码”添加、编辑、筛选或删除。',
        'ko-KR': '저장된 로그인 정보: 비밀번호는 Navide 자체 대화 상자에 입력하고 Navide가 Navide Browser에 채워 넣습니다. 에이전트는 비밀번호를 볼 수 없으며, 채울 때마다 Touch ID 또는 Windows Hello로 승인해야 합니다. 항목마다 "일반" 또는 "고위험"을 고를 수 있고, 고위험은 컴퓨터에서만 승인할 수 있습니다. 설정 → 계정 및 Agent → 저장된 로그인 정보에서 추가, 편집, 필터, 삭제할 수 있습니다.',
        'es-ES': 'Inicios de sesión guardados: escribes la contraseña en el propio diálogo de Navide y Navide la rellena en Navide Browser. Los agents nunca ven la contraseña, y cada relleno necesita tu aprobación con Touch ID o Windows Hello. Marca cada uno como Estándar o Riesgo alto; uno de riesgo alto solo se aprueba en el ordenador. Añádelos, edítalos, fíltralos o elimínalos en Ajustes → Cuentas y agents → Inicios de sesión guardados.',
        'fr-FR': 'Identifiants enregistrés : vous tapez le mot de passe dans la boîte de dialogue de Navide, et Navide le remplit dans Navide Browser. Les agents ne voient jamais le mot de passe, et chaque remplissage demande votre accord avec Touch ID ou Windows Hello. Classez chaque identifiant en Standard ou Risque élevé, un identifiant à risque élevé ne s’approuve que sur l’ordinateur. Ajoutez, modifiez, filtrez ou supprimez-les dans Réglages → Comptes et agents → Identifiants enregistrés.',
        'de-DE': 'Gesicherte Anmeldungen: Du gibst das Passwort in Navides eigenem Dialog ein, und Navide füllt es in Navide Browser ein. Agents sehen das Passwort nie, und jedes Ausfüllen braucht deine Zustimmung mit Touch ID oder Windows Hello. Markiere eine Anmeldung als Standard oder Hohes Risiko; eine mit hohem Risiko lässt sich nur am Computer bestätigen. Hinzufügen, bearbeiten, filtern oder löschen unter Einstellungen → Konten und Agents → Gesicherte Anmeldungen.',
        'pt-BR': 'Logins salvos: você digita a senha na própria janela do Navide e o Navide a preenche no Navide Browser. Os agents nunca veem a senha, e cada preenchimento precisa da sua aprovação com Touch ID ou Windows Hello. Marque cada login como Padrão ou Risco alto; um de risco alto só pode ser aprovado no computador. Adicione, edite, filtre ou exclua em Configurações → Contas e agents → Logins salvos.',
        'ru-RU': 'Сохранённые входы: пароль вводится в собственном окне Navide, и Navide сам вписывает его в Navide Browser. Агенты никогда не видят пароль, а каждое заполнение требует вашего подтверждения через Touch ID или Windows Hello. Каждому входу можно задать уровень «Обычный» или «Высокий риск»; вход с высоким риском подтверждается только на компьютере. Добавляйте, изменяйте, фильтруйте и удаляйте их в «Настройки → Аккаунты и агенты → Сохранённые входы».',
        'vi-VN': 'Thông tin đăng nhập đã lưu: bạn nhập mật khẩu trong hộp thoại riêng của Navide, rồi Navide điền vào Navide Browser. Agent không bao giờ thấy mật khẩu, và mỗi lần điền đều cần bạn duyệt bằng Touch ID hoặc Windows Hello. Mỗi mục có thể đặt là Thông thường hoặc Rủi ro cao; mục rủi ro cao chỉ duyệt được trên máy tính. Thêm, sửa, lọc hoặc xóa trong Cài đặt → Tài khoản và agent → Thông tin đăng nhập đã lưu.',
      },
      {
        'zh-TW': '美化檢視變成一段對話：執行中的輸出顯示在「處理過程」卡片，選單直接點選，按「接手」就能直接打字給 CLI。更新後重開分格、市集安裝、下載更新這類長時間的工作，集中顯示在通知鈴旁。分格可以加入「我的最愛」，「設定 → 外觀 → 分格文字」可以調字型、大小和顏色。',
        'en-US': 'The Formatted view is one conversation: live output sits on a Process card, menus are cards you click, and Take over sends your keys straight to the CLI. Long jobs, such as panes reopening after an update, Marketplace installs and the update download, show next to the bell. Heart a pane to add it to Favorites, and set the font, size and colours in Settings → Appearance → Pane text.',
        'ja-JP': '整形ビューがひとつの会話に：実行中の出力は「処理の流れ」カードに表示され、メニューはクリックで選べ、「引き継ぐ」でキー入力をそのまま CLI に送れます。更新後のペインの再オープン、マーケットプレイスのインストール、更新のダウンロードなど時間のかかる作業は通知ベルの横にまとめて表示されます。ペインはお気に入りに追加でき、「設定 → 外観 → ペインの文字」でフォント・サイズ・色を変えられます。',
        'zh-CN': '美化视图变成一段对话：运行中的输出显示在“处理过程”卡片里，菜单可以直接点选，点“接管”就能直接给 CLI 打字。更新后重开分格、市场安装、下载更新这类耗时的工作，集中显示在通知铃旁边。分格可以加入“我的收藏”，“设置 → 外观 → 分格文字”可以调字体、大小和颜色。',
        'ko-KR': '서식 보기가 하나의 대화로: 실행 중인 출력은 "처리 과정" 카드에 표시되고, 메뉴는 클릭해서 고르며, "넘겨받기"로 키 입력을 CLI에 바로 보낼 수 있습니다. 업데이트 후 창 다시 열기, 마켓플레이스 설치, 업데이트 다운로드 같은 오래 걸리는 작업은 알림 벨 옆에 모아 보여 줍니다. 창을 즐겨찾기에 추가할 수 있고, 설정 → 모양 → 창 텍스트에서 글꼴, 크기, 색을 바꿀 수 있습니다.',
        'es-ES': 'La vista formateada es una sola conversación: la salida en curso aparece en una tarjeta Proceso, los menús son tarjetas en las que haces clic y Tomar el control envía tus teclas directamente a la CLI. Los trabajos largos, como reabrir panes tras una actualización, las instalaciones del Marketplace y la descarga de la actualización, se muestran junto a la campana. Marca un pane como favorito y ajusta la fuente, el tamaño y los colores en Ajustes → Apariencia → Texto del panel.',
        'fr-FR': 'La vue mise en forme devient une seule conversation : la sortie en cours s’affiche sur une carte Déroulement, les menus sont des cartes sur lesquelles cliquer, et Prendre la main envoie vos touches directement à la CLI. Les tâches longues, comme la réouverture des panes après une mise à jour, les installations du Marketplace et le téléchargement de la mise à jour, s’affichent à côté de la cloche. Ajoutez un pane aux favoris, et réglez la police, la taille et les couleurs dans Réglages → Apparence → Texte des volets.',
        'de-DE': 'Die formatierte Ansicht ist ein Gespräch: Laufende Ausgabe steht auf einer Ablauf-Karte, Menüs sind Karten zum Anklicken, und Übernehmen schickt deine Tastatureingaben direkt an die CLI. Lange Aufgaben wie das Wiederöffnen von Bereichen nach einem Update, Marketplace-Installationen und der Update-Download erscheinen neben der Glocke. Markiere einen Bereich als Favorit und stelle Schrift, Größe und Farben unter Einstellungen → Darstellung → Bereichstext ein.',
        'pt-BR': 'A visualização formatada é uma só conversa: a saída em andamento fica em um cartão Processo, os menus são cartões em que você clica e Assumir envia suas teclas direto para a CLI. Tarefas longas, como reabrir painéis após uma atualização, instalações do Marketplace e o download da atualização, aparecem ao lado do sino. Favorite um painel e ajuste fonte, tamanho e cores em Configurações → Aparência → Texto do painel.',
        'ru-RU': 'Оформленный вид стал одним разговором: текущий вывод показывается на карточке «Ход работы», меню — это карточки, по которым можно щёлкнуть, а «Перехватить» отправляет ваши нажатия клавиш прямо в CLI. Долгие задачи, например повторное открытие панелей после обновления, установки из Marketplace и загрузка обновления, показываются рядом с колокольчиком. Панель можно добавить в избранное, а шрифт, размер и цвета настраиваются в «Настройки → Внешний вид → Текст панелей».',
        'vi-VN': 'Chế độ định dạng thành một cuộc trò chuyện: đầu ra đang chạy nằm trên thẻ Quá trình xử lý, menu là các thẻ để bấm chọn, và Tiếp quản gửi phím bạn gõ thẳng tới CLI. Các việc lâu như mở lại khung sau khi cập nhật, cài đặt từ Marketplace và tải bản cập nhật hiển thị cạnh chuông thông báo. Thêm khung vào mục Yêu thích, và chỉnh phông chữ, cỡ chữ, màu sắc trong Cài đặt → Giao diện → Chữ trong khung.',
      },
      {
        'zh-TW': '在 Telegram：群組頻道可以接到 Telegram 的主題或整個群組；/sync 一次列出同步進來、等你處理的技能、MCP 伺服器和 Prompt 技能；/account 在每個帳號上顯示最先用完的額度和重置時間；在私訊裡用 /revoke all 一次撤銷所有分享連結。從聊天要求的確認卡，只會回到同一個聊天平台。',
        'en-US': 'In Telegram: connect a group chat to a Telegram topic or a whole group; /sync lists the synced skills, MCP servers and prompts waiting for you in one message; /account shows on each account the quota that runs out first and when it resets; /revoke all in your direct chat revokes every share link. A card you ask for from a chat comes back only on that chat’s platform.',
        'ja-JP': 'Telegram で：グループチャットを Telegram のトピックやグループ全体につなげられます。/sync は同期されて対応待ちのスキル・MCP サーバー・プロンプトを 1 通にまとめて表示し、/account は各アカウントで最初に尽きる枠とリセット時刻を表示し、ダイレクトチャットの /revoke all ですべての共有リンクを取り消せます。チャットから求めた確認カードは、そのチャットと同じプラットフォームにだけ届きます。',
        'zh-CN': '在 Telegram：群组频道可以接到 Telegram 的话题或整个群组；/sync 一次列出同步进来、等你处理的技能、MCP 服务器和 Prompt 技能；/account 在每个账号上显示最先用完的额度和重置时间；在私聊里用 /revoke all 一次撤销所有分享链接。从聊天发起的确认卡，只会回到同一个聊天平台。',
        'ko-KR': 'Telegram에서: 그룹 채팅을 Telegram 주제나 그룹 전체에 연결할 수 있습니다. /sync는 동기화되어 처리를 기다리는 스킬, MCP 서버, 프롬프트를 한 메시지로 보여 주고, /account는 계정마다 가장 먼저 소진되는 한도와 재설정 시각을 보여 주며, 개인 채팅의 /revoke all로 모든 공유 링크를 취소할 수 있습니다. 채팅에서 요청한 확인 카드는 그 채팅과 같은 플랫폼으로만 돌아옵니다.',
        'es-ES': 'En Telegram: conecta un chat de grupo a un tema de Telegram o a un grupo entero; /sync muestra en un solo mensaje los skills, servidores MCP y prompts sincronizados que te esperan; /account muestra en cada cuenta la cuota que se agota primero y cuándo se restablece; /revoke all en tu chat directo revoca todos los enlaces para compartir. Una tarjeta que pides desde un chat vuelve solo a la plataforma de ese chat.',
        'fr-FR': 'Dans Telegram : reliez une discussion de groupe à un sujet Telegram ou à un groupe entier, /sync liste en un seul message les skills, serveurs MCP et prompts synchronisés qui vous attendent, /account affiche sur chaque compte le quota qui s’épuise en premier et l’heure de sa remise à zéro, et /revoke all dans votre chat direct révoque tous les liens de partage. Une carte demandée depuis un chat revient uniquement sur la plateforme de ce chat.',
        'de-DE': 'In Telegram: Verbinde einen Gruppenchat mit einem Telegram-Thema oder einer ganzen Gruppe; /sync zeigt die synchronisierten Skills, MCP-Server und Prompts, die auf dich warten, in einer Nachricht; /account zeigt bei jedem Konto das Kontingent, das zuerst aufgebraucht ist, und wann es zurückgesetzt wird; /revoke all im Direktchat widerruft alle Freigabelinks. Eine Karte, die du aus einem Chat anforderst, kommt nur auf der Plattform dieses Chats zurück.',
        'pt-BR': 'No Telegram: conecte um chat em grupo a um tópico do Telegram ou a um grupo inteiro; /sync lista em uma só mensagem as skills, servidores MCP e prompts sincronizados que esperam por você; /account mostra em cada conta a cota que acaba primeiro e quando ela é renovada; /revoke all no seu chat direto revoga todos os links de compartilhamento. Um cartão pedido por um chat volta só para a plataforma desse chat.',
        'ru-RU': 'В Telegram: групповой чат можно подключить к теме Telegram или ко всей группе; /sync одним сообщением показывает синхронизированные навыки, MCP-серверы и промпты, ждущие вашего решения; /account показывает у каждого аккаунта лимит, который закончится первым, и время его сброса; /revoke all в личном чате отзывает все ссылки для общего доступа. Карточка, запрошенная из чата, приходит только на платформу этого чата.',
        'vi-VN': 'Trên Telegram: kết nối trò chuyện nhóm với một chủ đề Telegram hoặc cả nhóm; /sync liệt kê trong một tin nhắn các skill, máy chủ MCP và prompt đã đồng bộ đang chờ bạn; /account hiển thị trên mỗi tài khoản hạn mức sẽ hết trước và thời điểm đặt lại; /revoke all trong chat riêng thu hồi mọi liên kết chia sẻ. Thẻ bạn yêu cầu từ một chat chỉ quay về đúng nền tảng của chat đó.',
      },
      {
        'zh-TW': '更安心：「設定 → 安全」新增 Guard 總開關，一次管理危險指令檢查、Navide 外掛的網路限制和無人值守的 Webhook，而且不能從聊天關掉。AI 建立或撤銷分享連結前會先問你；你接手 Navide Browser 時，AI 會先暫停。',
        'en-US': 'Safer: a Guard master switch in Settings → Security covers the dangerous-command check, Navide plugin network limits and unattended webhooks, and cannot be turned off from a chat. An agent asks you before it creates or revokes a share link, and pauses while you take over Navide Browser.',
        'ja-JP': 'より安心に：「設定 → セキュリティ」に Guard のメインスイッチが加わり、危険なコマンドのチェック、Navide プラグインのネットワーク制限、無人実行の Webhook をまとめて扱えます。チャットからはオフにできません。エージェントは共有リンクを作成・取り消す前にあなたに確認し、あなたが Navide Browser を操作している間は一時停止します。',
        'zh-CN': '更安心：“设置 → 安全”新增 Guard 总开关，一次管理危险命令检查、Navide 插件的网络限制和无人值守的 Webhook，而且不能从聊天关掉。AI 创建或撤销分享链接前会先问你；你接手 Navide Browser 时，AI 会先暂停。',
        'ko-KR': '더 안심하고: 설정 → 보안에 Guard 마스터 스위치가 생겨 위험한 명령 검사, Navide 플러그인 네트워크 제한, 무인 Webhook을 한곳에서 다룹니다. 채팅에서는 끌 수 없습니다. 에이전트는 공유 링크를 만들거나 취소하기 전에 먼저 묻고, 사용자가 Navide Browser를 넘겨받는 동안에는 멈춥니다.',
        'es-ES': 'Más seguro: un interruptor general de Guard en Ajustes → Seguridad abarca la comprobación de comandos peligrosos, los límites de red de los plugins de Navide y los webhooks desatendidos, y no se puede apagar desde un chat. Un agent te pregunta antes de crear o revocar un enlace para compartir, y se detiene mientras tomas el control de Navide Browser.',
        'fr-FR': 'Plus sûr : un interrupteur principal de Guard dans Réglages → Sécurité couvre la vérification des commandes dangereuses, les limites réseau des plugins Navide et les webhooks sans surveillance, et ne peut pas être coupé depuis un chat. Un agent vous demande avant de créer ou de révoquer un lien de partage, et se met en pause pendant que vous prenez la main sur Navide Browser.',
        'de-DE': 'Sicherer: Ein Guard-Hauptschalter unter Einstellungen → Sicherheit umfasst die Prüfung gefährlicher Befehle, die Netzwerkgrenzen von Navide-Plugins und unbeaufsichtigte Webhooks und lässt sich nicht aus einem Chat abschalten. Ein Agent fragt dich, bevor er einen Freigabelink erstellt oder widerruft, und pausiert, während du Navide Browser übernimmst.',
        'pt-BR': 'Mais seguro: uma chave geral do Guard em Configurações → Segurança cobre a verificação de comandos perigosos, os limites de rede dos plugins do Navide e os webhooks sem supervisão, e não pode ser desligada por um chat. Um agent pergunta antes de criar ou revogar um link de compartilhamento e pausa enquanto você assume o Navide Browser.',
        'ru-RU': 'Надёжнее: в «Настройки → Безопасность» появился главный переключатель Guard: он охватывает проверку опасных команд, сетевые ограничения плагинов Navide и вебхуки без присмотра, и его нельзя выключить из чата. Агент спрашивает вас, прежде чем создать или отозвать ссылку для общего доступа, и ставится на паузу, пока вы управляете Navide Browser.',
        'vi-VN': 'An tâm hơn: công tắc chính của Guard trong Cài đặt → Bảo mật quản lý kiểm tra lệnh nguy hiểm, giới hạn mạng của plugin Navide và webhook chạy không giám sát, và không thể tắt từ chat. Agent sẽ hỏi bạn trước khi tạo hoặc thu hồi liên kết chia sẻ, và tạm dừng khi bạn tiếp quản Navide Browser.',
      },
      {
        'zh-TW': '更新與帳號：更新後分格分批接回，正在工作的先回來，通知會列出是哪幾個；「設定 → 一般 → 自動叫醒時的接續方式」可以選每次都問、從摘要接續或接續完整對話。Navide Cloud 的帳號頁統一在 cloud.navide.dev，舊網址會自動轉過去。',
        'en-US': 'Updates and account: after an update, panes come back in batches, working ones first, and the notice names them. Settings → General → When a pane is woken automatically chooses whether to ask, resume from the summary or resume the full session. Navide Cloud account pages are now at cloud.navide.dev, and the old addresses take you there.',
        'ja-JP': '更新とアカウント：更新後、ペインは作業中のものから順にまとめて戻り、通知でどのペインかがわかります。「設定 → 一般 → 自動で起こしたときの再開方法」で、毎回確認する・要約から再開する・会話全体を再開するを選べます。Navide Cloud のアカウントページは cloud.navide.dev にまとまり、以前のアドレスからも自動で移動します。',
        'zh-CN': '更新与账号：更新后分格分批接回，正在工作的先回来，通知会列出是哪几个；“设置 → 一般 → 自动唤醒时的接续方式”可以选每次都问、从摘要接续或接续完整对话。Navide Cloud 的账号页统一在 cloud.navide.dev，旧网址会自动跳转过去。',
        'ko-KR': '업데이트와 계정: 업데이트 후 창은 작업 중인 것부터 묶어서 돌아오고, 알림에 어떤 창인지 표시됩니다. 설정 → 일반 → 자동으로 깨울 때 이어가는 방식에서 매번 묻기, 요약에서 이어가기, 전체 대화 이어가기 중에서 고를 수 있습니다. Navide Cloud 계정 페이지는 cloud.navide.dev로 모였고, 예전 주소로 들어가도 자동으로 이동합니다.',
        'es-ES': 'Actualizaciones y cuenta: tras una actualización, los panes vuelven por tandas, primero los que estaban trabajando, y el aviso dice cuáles son. Ajustes → General → Al despertar un panel automáticamente elige si preguntar, reanudar desde el resumen o reanudar la sesión completa. Las páginas de la cuenta de Navide Cloud están ahora en cloud.navide.dev, y las direcciones antiguas te llevan allí.',
        'fr-FR': 'Mises à jour et compte : après une mise à jour, les panes reviennent par lots, ceux qui travaillaient d’abord, et l’avis les nomme. Réglages → Général → Quand un panneau est réveillé automatiquement permet de choisir entre demander, reprendre depuis le résumé ou reprendre la session complète. Les pages du compte Navide Cloud sont désormais sur cloud.navide.dev, et les anciennes adresses y mènent.',
        'de-DE': 'Updates und Konto: Nach einem Update kommen die Bereiche in Gruppen zurück, die arbeitenden zuerst, und die Mitteilung nennt sie. Unter Einstellungen → Allgemein → Wenn ein Bereich automatisch geweckt wird wählst du, ob gefragt, ab der Zusammenfassung oder mit der ganzen Sitzung fortgesetzt wird. Die Kontoseiten von Navide Cloud liegen jetzt unter cloud.navide.dev, und die alten Adressen leiten dorthin weiter.',
        'pt-BR': 'Atualizações e conta: após uma atualização, os painéis voltam em lotes, primeiro os que estavam trabalhando, e o aviso diz quais são. Configurações → Geral → Quando um painel é acordado automaticamente escolhe entre perguntar, retomar pelo resumo ou retomar a sessão completa. As páginas da conta do Navide Cloud agora ficam em cloud.navide.dev, e os endereços antigos levam até lá.',
        'ru-RU': 'Обновления и аккаунт: после обновления панели возвращаются партиями, сначала те, что работали, и уведомление называет их. В «Настройки → Общие → Когда панель пробуждается автоматически» можно выбрать: спрашивать, продолжать с краткого содержания или продолжать весь сеанс. Страницы аккаунта Navide Cloud теперь на cloud.navide.dev, а старые адреса ведут туда.',
        'vi-VN': 'Cập nhật và tài khoản: sau khi cập nhật, các khung quay lại theo từng đợt, khung đang làm việc trước, và thông báo cho biết đó là những khung nào. Cài đặt → Chung → Khi khung được đánh thức tự động cho bạn chọn hỏi mỗi lần, tiếp tục từ bản tóm tắt hoặc tiếp tục toàn bộ phiên. Trang tài khoản Navide Cloud nay nằm ở cloud.navide.dev, và địa chỉ cũ sẽ tự chuyển tới đó.',
      },
      {
        'zh-TW': '已知限制：Windows 安裝檔仍未簽章；在 ARM 版 Windows 上，已經裝在 Program Files (x86) 的 Navide 更新後會留在原來的資料夾。',
        'en-US': 'Known limitations: Windows installers are still unsigned. On Windows on ARM, an existing installation in Program Files (x86) stays in that folder when it updates.',
        'ja-JP': '既知の制限：Windows のインストーラーはまだ署名されていません。ARM 版 Windows で Program Files (x86) にインストール済みの Navide は、更新後も同じフォルダーに残ります。',
        'zh-CN': '已知限制：Windows 安装包仍未签名；在 ARM 版 Windows 上，已经装在 Program Files (x86) 的 Navide 更新后会留在原来的文件夹。',
        'ko-KR': '알려진 제한: Windows 설치 파일은 아직 서명되지 않았습니다. ARM용 Windows에서 Program Files (x86)에 이미 설치된 Navide는 업데이트 후에도 그 폴더에 남습니다.',
        'es-ES': 'Limitaciones conocidas: los instaladores de Windows siguen sin firmar. En Windows on ARM, una instalación existente en Program Files (x86) se queda en esa carpeta al actualizarse.',
        'fr-FR': 'Limites connues : les installateurs Windows ne sont toujours pas signés. Sous Windows on ARM, une installation existante dans Program Files (x86) reste dans ce dossier lors de la mise à jour.',
        'de-DE': 'Bekannte Einschränkungen: Die Windows-Installer sind weiterhin nicht signiert. Unter Windows on ARM bleibt eine bestehende Installation in Program Files (x86) bei Updates in diesem Ordner.',
        'pt-BR': 'Limitações conhecidas: os instaladores do Windows ainda não são assinados. No Windows on ARM, uma instalação existente em Program Files (x86) continua nessa pasta ao ser atualizada.',
        'ru-RU': 'Известные ограничения: установщики для Windows по-прежнему не подписаны. В Windows on ARM уже установленный в Program Files (x86) Navide при обновлении остаётся в этой папке.',
        'vi-VN': 'Hạn chế đã biết: bộ cài Windows vẫn chưa được ký. Trên Windows on ARM, bản đã cài trong Program Files (x86) vẫn ở thư mục đó khi cập nhật.',
      },
    ],
  },
  {
    version: '0.2.57',
    videos: [
      { url: 'https://youtu.be/sum6hTgP-_s', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/FS3VPNrnFx4', kind: 'shorts' },
    ],
    title: {
      'zh-TW': '在卡片上確認 AI 的變更、從聊天回答更多 CLI 提問、更多聊天指令',
      'en-US': 'Confirm Agents’ Changes on a Card, Answer More CLI Prompts from a Chat and More Chat Commands',
      'ja-JP': 'AI の変更をカードで確認、チャットからより多くの CLI の質問に回答、チャットコマンドの追加',
      'zh-CN': '在卡片上确认 AI 的变更、从聊天回答更多 CLI 提问、更多聊天命令',
      'ko-KR': '카드에서 AI 변경 확인, 채팅에서 더 많은 CLI 질문에 답하기, 채팅 명령 추가',
      'es-ES': 'Confirmar en una tarjeta los cambios de los agentes, responder más preguntas de las CLI desde un chat y más comandos de chat',
      'fr-FR': 'Confirmer sur une carte les changements des agents, répondre à plus de questions des CLI depuis un chat et de nouvelles commandes de chat',
      'de-DE': 'Änderungen von Agenten auf einer Karte bestätigen, mehr CLI-Fragen aus einem Chat beantworten und mehr Chat-Befehle',
      'pt-BR': 'Confirmar em um cartão as mudanças dos agentes, responder mais perguntas das CLIs pelo chat e mais comandos de chat',
      'ru-RU': 'Подтверждение изменений агентов на карточке, ответы на больше вопросов CLI из чата и новые команды чата',
      'vi-VN': 'Xác nhận thay đổi của agent trên thẻ, trả lời thêm câu hỏi của CLI từ chat và thêm lệnh chat',
    },
    highlights: [
      {
        'zh-TW': '在卡片上確認 AI 的變更：AI 要替你改設定、外掛、聊天機器人、技能、排程、計畫、分享連結、帳號或裝置時，卡片會出現在它的分格上或通知鈴裡，也會傳到你在 Telegram、Slack、Discord 的私訊。你自己交代的事直接做，刪了不能復原的一律先問；從其他裝置同步進來的技能、MCP 伺服器或提示詞，也能在聊天裡核准。Guard 只能在這台電腦上開關，開啟 YOLO 或某個 CLI 的權限略過都要你核准。',
        'en-US': 'Confirm an agent’s changes on a card: when an agent asks to change settings, plugins, chat bots, skills, schedules, plans, share links, accounts or devices for you, a card appears on its pane or in the notification bell, and in your own direct chat on Telegram, Slack or Discord. What you asked for yourself runs at once, and a deletion that cannot be undone always asks. A skill, MCP server or prompt synced in from another device can be approved from the chat too. Guard can be turned on or off only on this computer, and turning on YOLO or a CLI’s permission bypass needs your approval.',
        'ja-JP': 'AI の変更をカードで確認：AI が設定、プラグイン、チャットボット、スキル、スケジュール、プラン、共有リンク、アカウント、デバイスを変更しようとすると、そのペインの上か通知ベルにカードが表示され、Telegram、Slack、Discord の自分あてのダイレクトメッセージにも届きます。自分で頼んだことはそのまま実行され、元に戻せない削除は必ず確認します。別のデバイスから同期されたスキル、MCP サーバー、プロンプトもチャットから承認できます。Guard のオン・オフはこのコンピューターでしかできず、YOLO や CLI の権限スキップをオンにするには承認が必要です。',
        'zh-CN': '在卡片上确认 AI 的变更：AI 要替你改设置、插件、聊天机器人、技能、调度、计划、分享链接、账号或设备时，卡片会出现在它的分格上或通知铃里，也会发到你在 Telegram、Slack、Discord 的私信。你自己交代的事直接做，删了不能恢复的一律先问；从其他设备同步进来的技能、MCP 服务器或提示词，也能在聊天里批准。Guard 只能在这台电脑上开关，开启 YOLO 或某个 CLI 的权限跳过都要你批准。',
        'ko-KR': '카드에서 AI 변경 확인: AI가 설정, 플러그인, 채팅 봇, 스킬, 일정, 계획, 공유 링크, 계정, 기기를 대신 바꾸려 하면 해당 pane 위나 알림 벨에 카드가 나타나고, Telegram, Slack, Discord의 내 DM으로도 전달됩니다. 직접 요청한 일은 바로 실행되고, 되돌릴 수 없는 삭제는 항상 먼저 묻습니다. 다른 기기에서 동기화된 스킬, MCP 서버, 프롬프트도 채팅에서 승인할 수 있습니다. Guard는 이 컴퓨터에서만 켜고 끌 수 있으며, YOLO나 CLI의 권한 건너뛰기를 켜려면 승인이 필요합니다.',
        'es-ES': 'Confirma en una tarjeta los cambios de un agente: cuando un agente pide cambiar por ti ajustes, plugins, bots de chat, skills, programaciones, planes, enlaces compartidos, cuentas o dispositivos, aparece una tarjeta sobre su pane o en la campana de notificaciones, y en tu chat directo de Telegram, Slack o Discord. Lo que pides tú mismo se hace al instante, y un borrado que no se puede deshacer siempre pregunta. Un skill, servidor MCP o prompt sincronizado desde otro dispositivo también se aprueba desde el chat. Guard solo se activa o desactiva en este ordenador, y activar YOLO o la omisión de permisos de una CLI necesita tu aprobación.',
        'fr-FR': 'Confirmez sur une carte les changements d’un agent : quand un agent demande à modifier pour vous des réglages, des plugins, des bots de chat, des skills, des planifications, des plans, des liens partagés, des comptes ou des appareils, une carte apparaît sur son pane ou dans la cloche des notifications, et dans votre chat direct sur Telegram, Slack ou Discord. Ce que vous demandez vous-même s’exécute aussitôt, et une suppression irréversible demande toujours confirmation. Un skill, un serveur MCP ou un prompt synchronisé depuis un autre appareil s’approuve aussi depuis le chat. Guard ne s’active ou se désactive que sur cet ordinateur, et activer YOLO ou le contournement des autorisations d’une CLI demande votre approbation.',
        'de-DE': 'Änderungen eines Agenten auf einer Karte bestätigen: Will ein Agent für Sie Einstellungen, Plugins, Chat-Bots, Skills, Zeitpläne, Pläne, Freigabelinks, Konten oder Geräte ändern, erscheint eine Karte auf seinem Bereich oder in der Benachrichtigungsglocke und in Ihrem Direktchat auf Telegram, Slack oder Discord. Was Sie selbst verlangt haben, läuft sofort, und ein Löschen, das sich nicht rückgängig machen lässt, fragt immer nach. Ein Skill, MCP-Server oder Prompt, der von einem anderen Gerät synchronisiert wurde, lässt sich ebenfalls im Chat genehmigen. Guard lässt sich nur an diesem Computer ein- und ausschalten, und YOLO oder die Berechtigungsumgehung einer CLI einzuschalten braucht Ihre Genehmigung.',
        'pt-BR': 'Confirme em um cartão as mudanças de um agente: quando um agente pede para mudar por você configurações, plugins, bots de chat, skills, agendamentos, planos, links compartilhados, contas ou dispositivos, um cartão aparece sobre o pane dele ou no sino de notificações, e no seu chat direto no Telegram, Slack ou Discord. O que você mesmo pediu é feito na hora, e uma exclusão que não pode ser desfeita sempre pergunta. Um skill, servidor MCP ou prompt sincronizado de outro dispositivo também pode ser aprovado pelo chat. O Guard só é ligado ou desligado neste computador, e ligar o YOLO ou a dispensa de permissões de uma CLI precisa da sua aprovação.',
        'ru-RU': 'Подтверждение изменений агента на карточке: когда агент хочет изменить за вас настройки, плагины, чат-ботов, навыки, расписания, планы, ссылки для общего доступа, аккаунты или устройства, карточка появляется над его панелью или в колокольчике уведомлений, а также в вашем личном чате в Telegram, Slack или Discord. То, о чём вы попросили сами, выполняется сразу, а удаление, которое нельзя отменить, всегда требует подтверждения. Навык, MCP-сервер или промпт, синхронизированный с другого устройства, тоже можно одобрить из чата. Guard включается и выключается только на этом компьютере, а включение YOLO или обхода разрешений для CLI требует вашего одобрения.',
        'vi-VN': 'Xác nhận thay đổi của agent trên thẻ: khi agent muốn thay bạn đổi cài đặt, plugin, bot chat, skill, lịch chạy, kế hoạch, liên kết chia sẻ, tài khoản hoặc thiết bị, một thẻ hiện trên pane của nó hoặc trong chuông thông báo, và trong chat riêng của bạn trên Telegram, Slack hoặc Discord. Việc bạn tự yêu cầu được làm ngay, còn thao tác xóa không thể hoàn tác luôn hỏi trước. Skill, máy chủ MCP hoặc prompt đồng bộ từ thiết bị khác cũng duyệt được từ chat. Guard chỉ bật hoặc tắt được trên máy tính này, và bật YOLO hay bỏ qua quyền của một CLI cần bạn duyệt.',
      },
      {
        'zh-TW': '從聊天回答更多 CLI 的提問：Codex 的信任與更新選單、Antigravity 的問卷（一次一題），以及 Goose、OpenCode、Kilo、Copilot、Qwen、Kimi、MCode 的提問和核准，包括複選與打字回答。在你的私訊裡可以選 CLI 自己的「不再詢問」選項，也能核准任何 Guard 等級的指令，並看到完整指令。Cursor、Droid、Muse、Pi、Hermes、Kiro、Devin、OpenClaw 的核准提問也認得出來，等你回覆的分格會轉到聊天，不會被閒置回收。',
        'en-US': 'Answer more CLI prompts from a chat: Codex’s trust and update menus, Antigravity’s questionnaire one question at a time, and the questions and approvals of Goose, OpenCode, Kilo, Copilot, Qwen, Kimi and MCode, including multiple choice and typed answers. In your private chat you can pick the CLI’s own "don’t ask again" choices and approve a command at any Guard level, with the whole command shown. Approval prompts from Cursor, Droid, Muse, Pi, Hermes, Kiro, Devin and OpenClaw are recognized, so a waiting pane is relayed to you and not reclaimed.',
        'ja-JP': 'チャットからより多くの CLI の質問に回答：Codex の信頼・更新メニュー、Antigravity のアンケート（1 問ずつ）、Goose、OpenCode、Kilo、Copilot、Qwen、Kimi、MCode の質問と承認に、複数選択や入力式の回答も含めて答えられます。自分あてのチャットでは、CLI 自身の「今後は確認しない」を選んだり、Guard のどのレベルのコマンドでも全文を見たうえで承認したりできます。Cursor、Droid、Muse、Pi、Hermes、Kiro、Devin、OpenClaw の承認プロンプトも認識するので、返事を待っているペインはチャットに転送され、回収されません。',
        'zh-CN': '从聊天回答更多 CLI 的提问：Codex 的信任与更新菜单、Antigravity 的问卷（一次一题），以及 Goose、OpenCode、Kilo、Copilot、Qwen、Kimi、MCode 的提问和批准，包括多选与打字回答。在你的私信里可以选 CLI 自己的“不再询问”选项，也能批准任何 Guard 等级的命令，并看到完整命令。Cursor、Droid、Muse、Pi、Hermes、Kiro、Devin、OpenClaw 的批准提问也认得出来，等你回复的分格会转到聊天，不会被闲置回收。',
        'ko-KR': '채팅에서 더 많은 CLI 질문에 답하기: Codex의 신뢰·업데이트 메뉴, 한 번에 한 문항씩 답하는 Antigravity 설문, Goose, OpenCode, Kilo, Copilot, Qwen, Kimi, MCode의 질문과 승인에 복수 선택이나 직접 입력으로도 답할 수 있습니다. 내 DM에서는 CLI 자체의 "다시 묻지 않기"를 고를 수 있고, 어떤 Guard 수준의 명령이든 전체 명령을 보고 승인할 수 있습니다. Cursor, Droid, Muse, Pi, Hermes, Kiro, Devin, OpenClaw의 승인 요청도 인식하므로, 답을 기다리는 pane은 채팅으로 전달되고 회수되지 않습니다.',
        'es-ES': 'Responde más preguntas de las CLI desde un chat: los menús de confianza y actualización de Codex, el cuestionario de Antigravity pregunta a pregunta, y las preguntas y aprobaciones de Goose, OpenCode, Kilo, Copilot, Qwen, Kimi y MCode, incluidas las de opción múltiple y las respuestas escritas. En tu chat privado puedes elegir las opciones "no volver a preguntar" de la propia CLI y aprobar un comando de cualquier nivel de Guard, viendo el comando completo. Se reconocen las solicitudes de aprobación de Cursor, Droid, Muse, Pi, Hermes, Kiro, Devin y OpenClaw, así que un pane que espera se te reenvía y no se cierra por inactividad.',
        'fr-FR': 'Répondez à plus de questions des CLI depuis un chat : les menus de confiance et de mise à jour de Codex, le questionnaire d’Antigravity une question à la fois, et les questions et approbations de Goose, OpenCode, Kilo, Copilot, Qwen, Kimi et MCode, y compris les choix multiples et les réponses saisies. Dans votre chat privé, vous pouvez choisir les options « ne plus demander » de la CLI et approuver une commande de n’importe quel niveau de Guard, en voyant la commande entière. Les demandes d’approbation de Cursor, Droid, Muse, Pi, Hermes, Kiro, Devin et OpenClaw sont reconnues : un pane en attente vous est relayé et n’est pas fermé pour inactivité.',
        'de-DE': 'Mehr CLI-Fragen aus einem Chat beantworten: die Vertrauens- und Update-Menüs von Codex, den Fragebogen von Antigravity Frage für Frage sowie die Fragen und Freigaben von Goose, OpenCode, Kilo, Copilot, Qwen, Kimi und MCode, auch mit Mehrfachauswahl und getippten Antworten. In Ihrem privaten Chat können Sie die eigenen „Nicht mehr fragen“-Optionen der CLI wählen und einen Befehl jeder Guard-Stufe genehmigen, wobei der ganze Befehl angezeigt wird. Freigabeabfragen von Cursor, Droid, Muse, Pi, Hermes, Kiro, Devin und OpenClaw werden erkannt, sodass ein wartender Bereich an Sie weitergeleitet und nicht wegen Leerlaufs geschlossen wird.',
        'pt-BR': 'Responda mais perguntas das CLIs pelo chat: os menus de confiança e atualização do Codex, o questionário do Antigravity uma pergunta por vez, e as perguntas e aprovações de Goose, OpenCode, Kilo, Copilot, Qwen, Kimi e MCode, incluindo múltipla escolha e respostas digitadas. No seu chat privado, você escolhe as opções "não perguntar de novo" da própria CLI e aprova um comando de qualquer nível do Guard, vendo o comando inteiro. Os pedidos de aprovação de Cursor, Droid, Muse, Pi, Hermes, Kiro, Devin e OpenClaw são reconhecidos, então um pane esperando é repassado a você e não é fechado por inatividade.',
        'ru-RU': 'Ответы на больше вопросов CLI из чата: меню доверия и обновления Codex, анкета Antigravity по одному вопросу, а также вопросы и запросы одобрения Goose, OpenCode, Kilo, Copilot, Qwen, Kimi и MCode, включая множественный выбор и ответы текстом. В личном чате можно выбрать собственные варианты CLI «больше не спрашивать» и одобрить команду любого уровня Guard, видя её целиком. Запросы одобрения Cursor, Droid, Muse, Pi, Hermes, Kiro, Devin и OpenClaw распознаются, поэтому ожидающая панель пересылается вам и не закрывается как простаивающая.',
        'vi-VN': 'Trả lời thêm câu hỏi của CLI từ chat: menu tin cậy và cập nhật của Codex, bảng hỏi của Antigravity từng câu một, cùng các câu hỏi và yêu cầu duyệt của Goose, OpenCode, Kilo, Copilot, Qwen, Kimi và MCode, kể cả chọn nhiều và trả lời bằng cách gõ. Trong chat riêng, bạn chọn được các tùy chọn "không hỏi lại" của chính CLI và duyệt lệnh ở mọi mức Guard, xem được toàn bộ lệnh. Yêu cầu duyệt của Cursor, Droid, Muse, Pi, Hermes, Kiro, Devin và OpenClaw đều được nhận ra, nên pane đang chờ sẽ được chuyển tới bạn và không bị thu hồi khi rảnh.',
      },
      {
        'zh-TW': '聊天裡能做更多事：/cli 用按鈕切換 CLI；/account 顯示每個帳號的額度和重置時間，也能只換綁定的分格；新增 /reconnect、/restart_tools、/diff、/pending、/verbosity。通知附上按鈕，可以重新連線、重開或救回分格、讓流程繼續、下載更新；沒開視窗時，/wake 會打開 Navide 視窗。「設定 → 聊天室」可以另外選聊天訊息的語言，Telegram 直接顯示圖片和影片，送不出去的訊息會再送一次。',
        'en-US': 'More from a chat: /cli switches CLI with buttons; /account shows every account’s quota and reset times and can switch only the bound pane; /reconnect, /restart_tools, /diff, /pending and /verbosity are new. Notices carry buttons to reconnect, restart or rescue a pane, continue a pipeline or download an update, and /wake opens a Navide window when none is open. Settings → Channels can set the chat message language, Telegram shows pictures and videos inline, and messages that fail to send are sent again.',
        'ja-JP': 'チャットでできることが増えました：/cli はボタンで CLI を切り替え、/account はすべてのアカウントの使用量とリセット時刻を表示し、紐づいたペインだけを切り替えることもできます。/reconnect、/restart_tools、/diff、/pending、/verbosity が加わりました。通知には、ペインの再接続・再起動・救出、パイプラインの続行、更新のダウンロードといったボタンが付き、ウィンドウが開いていなくても /wake で Navide のウィンドウが開きます。「設定 → チャット連携」でチャットメッセージの言語を選べ、Telegram では画像や動画がそのまま表示され、送れなかったメッセージは再送されます。',
        'zh-CN': '聊天里能做更多事：/cli 用按钮切换 CLI；/account 显示每个账号的额度和重置时间，也能只换绑定的分格；新增 /reconnect、/restart_tools、/diff、/pending、/verbosity。通知附上按钮，可以重新连接、重启或救回分格、让流程继续、下载更新；没开窗口时，/wake 会打开 Navide 窗口。“设置 → 聊天室”可以另外选聊天消息的语言，Telegram 直接显示图片和视频，发不出去的消息会再发一次。',
        'ko-KR': '채팅에서 더 많은 일: /cli는 버튼으로 CLI를 바꾸고, /account는 모든 계정의 사용량과 초기화 시간을 보여 주며 연결된 pane만 바꿀 수도 있습니다. /reconnect, /restart_tools, /diff, /pending, /verbosity가 추가되었습니다. 알림에는 pane 다시 연결·다시 시작·구조, pipeline 계속, 업데이트 내려받기 버튼이 붙고, 창이 열려 있지 않으면 /wake가 Navide 창을 엽니다. 설정 → 채널에서 채팅 메시지 언어를 따로 고를 수 있고, Telegram에서는 사진과 동영상이 바로 보이며, 보내지 못한 메시지는 다시 보냅니다.',
        'es-ES': 'Más desde un chat: /cli cambia de CLI con botones; /account muestra la cuota y la hora de reinicio de cada cuenta y puede cambiar solo el pane vinculado; llegan /reconnect, /restart_tools, /diff, /pending y /verbosity. Los avisos traen botones para reconectar, reiniciar o rescatar un pane, continuar una pipeline o descargar una actualización, y /wake abre una ventana de Navide si no hay ninguna. En Ajustes → Channels puedes elegir el idioma de los mensajes del chat, Telegram muestra fotos y vídeos dentro del chat, y los mensajes que no se pudieron enviar se reenvían.',
        'fr-FR': 'Plus de choses depuis un chat : /cli change de CLI avec des boutons ; /account affiche le quota et l’heure de réinitialisation de chaque compte et peut ne changer que le pane lié ; /reconnect, /restart_tools, /diff, /pending et /verbosity font leur apparition. Les avis portent des boutons pour reconnecter, redémarrer ou secourir un pane, poursuivre un pipeline ou télécharger une mise à jour, et /wake ouvre une fenêtre Navide quand aucune n’est ouverte. Paramètres → Canaux permet de choisir la langue des messages du chat, Telegram affiche photos et vidéos directement, et les messages non envoyés sont renvoyés.',
        'de-DE': 'Mehr aus einem Chat: /cli wechselt die CLI per Schaltfläche; /account zeigt Kontingent und Rücksetzzeit jedes Kontos und kann nur den verknüpften Bereich wechseln; neu sind /reconnect, /restart_tools, /diff, /pending und /verbosity. Hinweise tragen Schaltflächen, um einen Bereich neu zu verbinden, neu zu starten oder zu retten, eine Pipeline fortzusetzen oder ein Update herunterzuladen, und /wake öffnet ein Navide-Fenster, wenn keines offen ist. Unter Einstellungen → Kanäle lässt sich die Sprache der Chat-Nachrichten wählen, Telegram zeigt Bilder und Videos direkt an, und Nachrichten, die nicht gesendet werden konnten, gehen erneut hinaus.',
        'pt-BR': 'Mais pelo chat: /cli troca de CLI com botões; /account mostra a cota e o horário de reinício de cada conta e pode trocar só o pane vinculado; chegam /reconnect, /restart_tools, /diff, /pending e /verbosity. Os avisos trazem botões para reconectar, reiniciar ou resgatar um pane, continuar um pipeline ou baixar uma atualização, e /wake abre uma janela do Navide quando não há nenhuma aberta. Em Configurações → Canais você escolhe o idioma das mensagens do chat, o Telegram mostra fotos e vídeos direto na conversa, e as mensagens que falharam são enviadas de novo.',
        'ru-RU': 'Больше возможностей в чате: /cli переключает CLI кнопками; /account показывает квоту и время сброса каждого аккаунта и может переключить только привязанную панель; появились /reconnect, /restart_tools, /diff, /pending и /verbosity. В уведомлениях есть кнопки, чтобы переподключить, перезапустить или спасти панель, продолжить конвейер или скачать обновление, а /wake открывает окно Navide, если ни одно не открыто. В разделе «Настройки → Каналы» можно выбрать язык сообщений в чатах, Telegram показывает фото и видео прямо в чате, а неотправленные сообщения отправляются повторно.',
        'vi-VN': 'Làm được nhiều hơn từ chat: /cli đổi CLI bằng nút bấm; /account hiện hạn mức và giờ đặt lại của từng tài khoản, và có thể chỉ đổi pane đang liên kết; có thêm /reconnect, /restart_tools, /diff, /pending và /verbosity. Thông báo có nút để kết nối lại, khởi động lại hoặc cứu pane, tiếp tục pipeline hay tải bản cập nhật, và /wake mở cửa sổ Navide khi chưa có cửa sổ nào. Trong Cài đặt → Kênh có thể chọn ngôn ngữ tin nhắn chat, Telegram hiện ảnh và video ngay trong chat, còn tin nhắn gửi không được sẽ được gửi lại.',
      },
      {
        'zh-TW': '視窗裡：在分格標題列就能切換 CLI 和模型，終端機檢視也可以。美化檢視、側邊欄卡片、指揮、Navide 市集和聊天頻道連線的外觀更清爽。送訊息給已被閒置回收的分格時，會先把它打開；排程面板多了「已刪除」分頁和「復原」，刪掉的排程 24 小時內都能還原。',
        'en-US': 'In the window: switch CLI and model from a pane’s title bar, in the terminal view too. The Formatted view, sidebar cards, commanders, the Navide Marketplace and Channel connections have a cleaner look. A message to a reclaimed pane opens it first, and the Schedule panel has a Deleted tab and Undo, so a deleted schedule can be restored for 24 hours.',
        'ja-JP': 'ウィンドウでは：ペインのタイトルバーから CLI とモデルを切り替えられます（ターミナル表示でも可）。整形表示、サイドバーのカード、コマンダー、Navide マーケットプレイス、チャンネル接続の見た目がすっきりしました。回収されたペインにメッセージを送ると先に開き、スケジュールパネルには「削除済み」タブと「元に戻す」が加わり、削除したスケジュールを 24 時間以内なら復元できます。',
        'zh-CN': '窗口里：在分格标题栏就能切换 CLI 和模型，终端视图也可以。美化视图、侧边栏卡片、指挥、Navide 市场和聊天频道连接的外观更清爽。发消息给已被闲置回收的分格时，会先把它打开；调度面板多了“已删除”标签页和“撤销”，删掉的调度 24 小时内都能还原。',
        'ko-KR': '창에서: pane 제목 표시줄에서 CLI와 모델을 바꿀 수 있고, 터미널 보기에서도 됩니다. 서식 보기, 사이드바 카드, 커맨더, Navide 마켓플레이스, 채널 연결의 모양이 더 깔끔해졌습니다. 회수된 pane에 메시지를 보내면 먼저 열고, 일정 패널에는 "삭제됨" 탭과 "되돌리기"가 생겨 삭제한 일정을 24시간 안에 복원할 수 있습니다.',
        'es-ES': 'En la ventana: cambia de CLI y de modelo desde la barra de título de un pane, también en la vista de terminal. La vista con formato, las tarjetas de la barra lateral, los comandantes, Navide Marketplace y Conexiones de canales tienen un aspecto más limpio. Un mensaje a un pane cerrado por inactividad lo abre primero, y el panel de Programación tiene una pestaña Eliminadas y Deshacer, así que una programación borrada se puede restaurar durante 24 horas.',
        'fr-FR': 'Dans la fenêtre : changez de CLI et de modèle depuis la barre de titre d’un pane, en vue terminal aussi. La vue mise en forme, les cartes de la barre latérale, les commandants, Navide Marketplace et Connexions des canaux ont un aspect plus net. Un message envoyé à un pane fermé pour inactivité l’ouvre d’abord, et le panneau Planification a un onglet Supprimées et Annuler, pour restaurer une planification supprimée pendant 24 heures.',
        'de-DE': 'Im Fenster: CLI und Modell wechseln Sie in der Titelleiste eines Bereichs, auch in der Terminalansicht. Die formatierte Ansicht, die Karten der Seitenleiste, die Kommandanten, Navide Marketplace und Kanalverbindungen wirken aufgeräumter. Eine Nachricht an einen wegen Leerlaufs geschlossenen Bereich öffnet ihn zuerst, und das Zeitplan-Panel hat einen Tab Gelöscht und Rückgängig, sodass ein gelöschter Zeitplan 24 Stunden lang wiederhergestellt werden kann.',
        'pt-BR': 'Na janela: troque de CLI e de modelo pela barra de título de um pane, também na visualização de terminal. A visualização formatada, os cartões da barra lateral, os comandantes, o Navide Marketplace e Conexões de canais ficaram mais limpos. Uma mensagem para um pane fechado por inatividade o abre primeiro, e o painel de Agendamento tem a aba Excluídos e Desfazer, então um agendamento excluído pode ser restaurado por 24 horas.',
        'ru-RU': 'В окне: CLI и модель можно сменить в строке заголовка панели, в том числе в режиме терминала. Форматированный вид, карточки боковой панели, командиры, Navide Marketplace и «Подключения каналов» выглядят аккуратнее. Сообщение панели, закрытой из-за простоя, сначала открывает её, а в разделе «Расписание» появились вкладка «Удалённые» и «Отменить», так что удалённое расписание можно восстановить в течение 24 часов.',
        'vi-VN': 'Trong cửa sổ: đổi CLI và mô hình ngay trên thanh tiêu đề của pane, cả ở chế độ terminal. Chế độ xem định dạng, thẻ ở thanh bên, chỉ huy, Navide Marketplace và Kết nối kênh trông gọn gàng hơn. Tin nhắn gửi tới pane đã bị thu hồi khi rảnh sẽ mở nó ra trước, và bảng Lịch có thêm tab Đã xóa cùng Hoàn tác, nên lịch đã xóa có thể khôi phục trong 24 giờ.',
      },
      {
        'zh-TW': '修正：更新重開後，每個開著的工作區的分格都會接回，不只畫面上的那一個；重新載入視窗會保留每個分格的工作狀態和背景工作；從聊天連續快速換帳號後，因額度用完停下的分格會接回，訊息也會等分格換好再送；回覆會用正確的標示送到聊天；聊天訊息裡一部分的密碼、密鑰和 token 會遮住（不是每一種都認得出來，請不要只靠它）；Git 復原面板的「重新安裝」恢復正常。',
        'en-US': 'Fixes: after an update restart, panes in every open workspace come back, not only the one on screen; reloading the window keeps each pane’s working state and background tasks; after quick account switches from a chat, panes stopped at the usage limit come back, and messages wait until their pane has switched; replies reach the chat under the right label; some passwords, secrets and tokens in chat messages are masked (not every kind is recognized, so do not rely on this alone); the Git recovery panel’s Reinstall works again.',
        'ja-JP': '修正：更新で再起動したあと、画面に出ているワークスペースだけでなく、開いているすべてのワークスペースのペインが戻ります。ウィンドウを再読み込みしても、各ペインの作業状態とバックグラウンドのタスクが保たれます。チャットから続けてアカウントを切り替えても、使用量の上限で止まったペインが戻り、メッセージはペインの切り替えが終わってから届きます。返信は正しいラベルでチャットに届きます。チャットのメッセージ内の一部のパスワード、シークレット、トークンが伏せられます（すべての種類を認識できるわけではないため、この機能だけに頼らないでください）。Git の復旧パネルの「再インストール」が再び使えます。',
        'zh-CN': '修复：更新重启后，每个打开的工作区的分格都会接回，不只是画面上的那一个；重新加载窗口会保留每个分格的工作状态和后台任务；从聊天连续快速换账号后，因额度用完停下的分格会接回，消息也会等分格换好再发；回复会用正确的标示发到聊天；聊天消息里一部分的密码、密钥和 token 会遮住（不是每一种都认得出来，请不要只靠它）；Git 恢复面板的“重新安装”恢复正常。',
        'ko-KR': '수정: 업데이트로 다시 시작한 뒤 화면에 보이는 작업 영역뿐 아니라 열려 있는 모든 작업 영역의 pane이 돌아옵니다. 창을 다시 불러와도 각 pane의 작업 상태와 백그라운드 작업이 유지됩니다. 채팅에서 계정을 연달아 빠르게 바꿔도 사용량 한도로 멈춘 pane이 돌아오고, 메시지는 pane 전환이 끝난 뒤 전달됩니다. 답장은 올바른 표시로 채팅에 도착합니다. 채팅 메시지의 일부 비밀번호, 시크릿, 토큰이 가려집니다(모든 종류를 알아보는 것은 아니므로 이 기능에만 의존하지 마세요). Git 복구 패널의 "다시 설치"가 다시 작동합니다.',
        'es-ES': 'Correcciones: tras un reinicio por actualización vuelven los panes de todas las áreas de trabajo abiertas, no solo la que está en pantalla; recargar la ventana conserva el estado de trabajo y las tareas en segundo plano de cada pane; tras varios cambios de cuenta rápidos desde un chat, los panes detenidos por el límite de uso vuelven, y los mensajes esperan a que su pane haya cambiado; las respuestas llegan al chat con la etiqueta correcta; algunas contraseñas, secretos y tokens en los mensajes del chat se ocultan (no se reconocen todos los tipos, así que no dependas solo de esto); Reinstalar en el panel de recuperación de Git vuelve a funcionar.',
        'fr-FR': 'Corrections : après un redémarrage de mise à jour, les panes de tous les espaces de travail ouverts reviennent, pas seulement celui à l’écran ; recharger la fenêtre conserve l’état de travail et les tâches en arrière-plan de chaque pane ; après plusieurs changements de compte rapides depuis un chat, les panes arrêtés par la limite d’utilisation reviennent, et les messages attendent que leur pane ait changé ; les réponses arrivent dans le chat avec le bon libellé ; certains mots de passe, secrets et jetons des messages du chat sont masqués (tous les types ne sont pas reconnus, ne comptez pas uniquement sur cette fonction) ; Réinstaller dans le panneau de récupération Git fonctionne de nouveau.',
        'de-DE': 'Korrekturen: Nach einem Neustart durch ein Update kommen die Bereiche aller offenen Arbeitsbereiche zurück, nicht nur die des angezeigten; ein Neuladen des Fensters behält Arbeitsstatus und Hintergrundaufgaben jedes Bereichs; nach mehreren schnellen Kontowechseln aus einem Chat kommen Bereiche, die am Nutzungslimit stehen geblieben sind, zurück, und Nachrichten warten, bis ihr Bereich gewechselt hat; Antworten erreichen den Chat mit der richtigen Kennzeichnung; einige Passwörter, Geheimnisse und Tokens in Chat-Nachrichten werden maskiert (nicht jede Art wird erkannt, verlassen Sie sich also nicht allein darauf); Neu installieren im Git-Wiederherstellungspanel funktioniert wieder.',
        'pt-BR': 'Correções: após um reinício de atualização, voltam os panes de todos os workspaces abertos, não só o que está na tela; recarregar a janela mantém o estado de trabalho e as tarefas em segundo plano de cada pane; depois de várias trocas rápidas de conta pelo chat, os panes parados pelo limite de uso voltam, e as mensagens esperam o pane terminar a troca; as respostas chegam ao chat com o rótulo certo; algumas senhas, segredos e tokens nas mensagens do chat são mascarados (nem todos os tipos são reconhecidos, então não dependa só disso); Reinstalar no painel de recuperação do Git voltou a funcionar.',
        'ru-RU': 'Исправления: после перезапуска при обновлении возвращаются панели всех открытых рабочих областей, а не только видимой; перезагрузка окна сохраняет рабочее состояние и фоновые задачи каждой панели; после нескольких быстрых смен аккаунта из чата панели, остановленные лимитом использования, возвращаются, а сообщения ждут, пока панель завершит смену; ответы приходят в чат с правильной подписью; некоторые пароли, секреты и токены в сообщениях чата скрываются (распознаются не все виды, поэтому не полагайтесь только на это); кнопка «Переустановить» в панели восстановления Git снова работает.',
        'vi-VN': 'Sửa lỗi: sau khi khởi động lại để cập nhật, pane của mọi workspace đang mở đều quay lại, không chỉ cái đang hiện; tải lại cửa sổ vẫn giữ trạng thái làm việc và tác vụ nền của từng pane; sau nhiều lần đổi tài khoản nhanh từ chat, các pane dừng vì hết hạn mức sẽ quay lại, và tin nhắn chờ đến khi pane đổi xong; câu trả lời tới chat với nhãn đúng; một số mật khẩu, khóa bí mật và token trong tin nhắn chat được che (không phải loại nào cũng được nhận ra, vì vậy đừng chỉ dựa vào tính năng này); nút Cài lại trong bảng khôi phục Git hoạt động trở lại.',
      },
      {
        'zh-TW': '已知限制：Windows 安裝檔仍未簽章。',
        'en-US': 'Known limitations: Windows installers are still unsigned.',
        'ja-JP': '既知の制限：Windows のインストーラーはまだ署名されていません。',
        'zh-CN': '已知限制：Windows 安装包仍未签名。',
        'ko-KR': '알려진 제한: Windows 설치 파일은 아직 서명되지 않았습니다.',
        'es-ES': 'Limitaciones conocidas: los instaladores de Windows aún no están firmados.',
        'fr-FR': 'Limites connues : les installeurs Windows ne sont toujours pas signés.',
        'de-DE': 'Bekannte Einschränkungen: Die Windows-Installer sind noch nicht signiert.',
        'pt-BR': 'Limitações conhecidas: os instaladores do Windows ainda não são assinados.',
        'ru-RU': 'Известные ограничения: установщики для Windows пока не подписаны.',
        'vi-VN': 'Hạn chế đã biết: bộ cài Windows vẫn chưa được ký.',
      },
    ],
  },
  {
    version: '0.2.56',
    videos: [
      { url: 'https://youtu.be/HIBZVdtVoyE', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/gQU7Ex3y_Ag', kind: 'shorts' },
    ],
    title: {
      'zh-TW': '美化檢視整理成一條對話、在 Telegram 核准更新、實驗性 ACP 分格',
      'en-US': 'The Formatted View as One Conversation, Approving Updates from Telegram and Experimental ACP Panes',
      'ja-JP': '整形表示がひとつの会話に、Telegram から更新を承認、実験的な ACP ペイン',
      'zh-CN': '美化视图整理成一条对话、在 Telegram 批准更新、实验性 ACP 分格',
      'ko-KR': '하나의 대화가 된 서식 보기, Telegram에서 업데이트 승인, 실험적인 ACP pane',
      'es-ES': 'La vista con formato como una sola conversación, aprobar actualizaciones desde Telegram y panes ACP experimentales',
      'fr-FR': 'La vue mise en forme en une seule conversation, l’approbation des mises à jour depuis Telegram et des panes ACP expérimentaux',
      'de-DE': 'Die formatierte Ansicht als ein Gespräch, Updates aus Telegram genehmigen und experimentelle ACP-Bereiche',
      'pt-BR': 'A visualização formatada como uma só conversa, aprovar atualizações pelo Telegram e panes ACP experimentais',
      'ru-RU': 'Форматированный вид как один разговор, одобрение обновлений из Telegram и экспериментальные ACP-панели',
      'vi-VN': 'Chế độ xem định dạng thành một cuộc trò chuyện, duyệt cập nhật từ Telegram và pane ACP thử nghiệm',
    },
    highlights: [
      {
        'zh-TW': '美化檢視整理成一條對話：狀態只顯示在分格標頭，CLI 需要你操作時才出現即時畫面，輸入框下方可以直接換模型。沒有輪數上限，可以一路捲回對話開頭；Antigravity、Cursor、OpenCode 等 CLI 讀得回開分格前的對話，沒有可讀紀錄的 Devin、Kiro 等 CLI 也看得到對話。',
        'en-US': 'The Formatted view as one conversation: status shows only in the pane header, the live screen appears only when the CLI needs you, and you can switch models right under the input box. There is no turn limit, so you can scroll back to the start; Antigravity, Cursor, OpenCode and others read back the conversation from before the pane opened, and CLIs with no readable log, such as Devin and Kiro, show the conversation too.',
        'ja-JP': '整形表示がひとつの会話に：状態はペインのヘッダーだけに表示され、CLI が操作を求めるときだけライブ画面が出ます。入力欄のすぐ下でモデルを切り替えられます。ターン数の上限がなくなり、会話の最初までさかのぼれます。Antigravity、Cursor、OpenCode などはペインを開く前の会話も読み込み、Devin や Kiro のように読める記録を持たない CLI でも会話が表示されます。',
        'zh-CN': '美化视图整理成一条对话：状态只显示在分格标头，CLI 需要你操作时才出现实时画面，输入框下方可以直接换模型。没有轮数上限，可以一路滚回对话开头；Antigravity、Cursor、OpenCode 等 CLI 读得回开分格前的对话，没有可读记录的 Devin、Kiro 等 CLI 也看得到对话。',
        'ko-KR': '하나의 대화가 된 서식 보기: 상태는 pane 헤더에만 표시되고, CLI가 조작을 요청할 때만 실시간 화면이 나타나며, 입력창 바로 아래에서 모델을 바꿀 수 있습니다. 턴 수 제한이 없어 대화 처음까지 거슬러 올라갈 수 있습니다. Antigravity, Cursor, OpenCode 등은 pane을 열기 전의 대화도 불러오고, Devin, Kiro처럼 읽을 수 있는 기록이 없는 CLI도 대화가 보입니다.',
        'es-ES': 'La vista con formato como una sola conversación: el estado aparece solo en la cabecera del pane, la pantalla en vivo solo cuando la CLI te necesita, y puedes cambiar de modelo justo debajo del cuadro de entrada. No hay límite de turnos, así que puedes volver al inicio; Antigravity, Cursor, OpenCode y otras recuperan la conversación de antes de abrir el pane, y las CLI sin registro legible, como Devin y Kiro, también muestran la conversación.',
        'fr-FR': 'La vue mise en forme en une seule conversation : l’état s’affiche seulement dans l’en-tête du pane, l’écran en direct n’apparaît que lorsque la CLI a besoin de vous, et vous changez de modèle juste sous la zone de saisie. Plus de limite de tours, vous pouvez remonter jusqu’au début ; Antigravity, Cursor, OpenCode et d’autres relisent la conversation d’avant l’ouverture du pane, et les CLI sans journal lisible, comme Devin et Kiro, affichent aussi la conversation.',
        'de-DE': 'Die formatierte Ansicht als ein Gespräch: Der Status steht nur in der Kopfzeile des Bereichs, der Live-Bildschirm erscheint nur, wenn die CLI Sie braucht, und das Modell wechseln Sie direkt unter dem Eingabefeld. Es gibt keine Rundenbegrenzung, Sie können bis zum Anfang zurückscrollen; Antigravity, Cursor, OpenCode und andere lesen das Gespräch von vor dem Öffnen des Bereichs ein, und CLIs ohne lesbares Protokoll wie Devin und Kiro zeigen das Gespräch ebenfalls.',
        'pt-BR': 'A visualização formatada como uma só conversa: o status aparece só no cabeçalho do pane, a tela ao vivo só quando a CLI precisa de você, e você troca de modelo logo abaixo da caixa de entrada. Não há limite de turnos, então dá para voltar ao início; Antigravity, Cursor, OpenCode e outras recuperam a conversa de antes de o pane abrir, e CLIs sem registro legível, como Devin e Kiro, também mostram a conversa.',
        'ru-RU': 'Форматированный вид как один разговор: статус показывается только в заголовке панели, живой экран появляется лишь тогда, когда CLI нужно ваше действие, а модель можно сменить прямо под полем ввода. Ограничения на число ходов нет, можно прокрутить до самого начала; Antigravity, Cursor, OpenCode и другие подгружают разговор, начатый до открытия панели, а CLI без читаемого журнала, например Devin и Kiro, тоже показывают разговор.',
        'vi-VN': 'Chế độ xem định dạng thành một cuộc trò chuyện: trạng thái chỉ hiện ở tiêu đề pane, màn hình trực tiếp chỉ xuất hiện khi CLI cần bạn thao tác, và bạn đổi mô hình ngay dưới ô nhập. Không còn giới hạn lượt, có thể cuộn về đầu cuộc trò chuyện; Antigravity, Cursor, OpenCode và các CLI khác đọc lại được cuộc trò chuyện trước khi mở pane, còn các CLI không có nhật ký đọc được như Devin và Kiro cũng hiện cuộc trò chuyện.',
      },
      {
        'zh-TW': '在 Telegram 核准更新：回「核准」，Navide 就會裝好新版，並接回每個分格繼續工作。每次更新重開後，右上角會告訴你接回了幾個分格；沒接回的會列出來，附上原因。',
        'en-US': 'Approve updates from Telegram: reply "approve" and Navide installs the new version, then reconnects every pane so it carries on. After each update restart, a notice at the top right says how many panes reconnected and lists any that did not, with the reason.',
        'ja-JP': 'Telegram から更新を承認：「承認」と返信すると、Navide が新しいバージョンをインストールし、すべてのペインを再接続して作業を続けます。更新で再起動するたびに、右上に再接続できたペインの数が表示され、できなかったペインは理由とともに一覧されます。',
        'zh-CN': '在 Telegram 批准更新：回复“批准”，Navide 就会装好新版，并接回每个分格继续工作。每次更新重启后，右上角会告诉你接回了几个分格；没接回的会列出来，附上原因。',
        'ko-KR': 'Telegram에서 업데이트 승인: "승인"이라고 답하면 Navide가 새 버전을 설치하고 모든 pane을 다시 연결해 작업을 이어 갑니다. 업데이트로 다시 시작할 때마다 오른쪽 위에 다시 연결된 pane 수가 표시되고, 연결되지 않은 pane은 이유와 함께 나열됩니다.',
        'es-ES': 'Aprueba actualizaciones desde Telegram: responde "aprobar" y Navide instala la nueva versión y vuelve a conectar cada pane para que siga trabajando. Tras cada reinicio por actualización, un aviso arriba a la derecha indica cuántos panes se reconectaron y enumera los que no, con el motivo.',
        'fr-FR': 'Approuvez les mises à jour depuis Telegram : répondez « approuver » et Navide installe la nouvelle version, puis reconnecte chaque pane pour qu’il continue. Après chaque redémarrage de mise à jour, un avis en haut à droite indique combien de panes se sont reconnectés et liste ceux qui ne l’ont pas fait, avec la raison.',
        'de-DE': 'Updates aus Telegram genehmigen: Antworten Sie „genehmigen“, dann installiert Navide die neue Version und verbindet jeden Bereich wieder, damit er weiterarbeitet. Nach jedem Neustart durch ein Update zeigt ein Hinweis oben rechts, wie viele Bereiche wieder verbunden sind, und nennt die übrigen mit Grund.',
        'pt-BR': 'Aprove atualizações pelo Telegram: responda "aprovar" e o Navide instala a nova versão e reconecta cada pane para continuar o trabalho. Após cada reinício de atualização, um aviso no canto superior direito mostra quantos panes se reconectaram e lista os que não, com o motivo.',
        'ru-RU': 'Одобрение обновлений из Telegram: ответьте «одобрить», и Navide установит новую версию, а затем снова подключит каждую панель, чтобы работа продолжилась. После каждого перезапуска при обновлении уведомление в правом верхнем углу показывает, сколько панелей подключилось, и перечисляет остальные с причиной.',
        'vi-VN': 'Duyệt cập nhật từ Telegram: trả lời "duyệt", Navide sẽ cài phiên bản mới rồi kết nối lại từng pane để tiếp tục làm việc. Sau mỗi lần khởi động lại để cập nhật, thông báo ở góc trên bên phải cho biết bao nhiêu pane đã kết nối lại và liệt kê những pane chưa được, kèm lý do.',
      },
      {
        'zh-TW': 'ACP 分格（實驗功能，預設關閉）：計畫、改檔差異和目前模式直接畫在對話裡；重開後會接回原本的對話；可以使用 Navide 的工具，權限請求會先經過安全檢查。除了 Claude Code，Gemini、Copilot、OpenCode 也能開成 ACP 分格，還可以帶著對話摘要換成另一個 CLI。',
        'en-US': 'ACP panes (experimental, off by default): plans, file diffs and the current mode are drawn in the conversation; a reopened pane resumes its conversation; and panes can use Navide’s tools, with permission requests going through the safety check first. Besides Claude Code, Gemini, Copilot and OpenCode can run as ACP panes, and a pane can switch to another CLI with a summary of the conversation.',
        'ja-JP': 'ACP ペイン（実験的機能、既定ではオフ）：プラン、ファイルの差分、現在のモードが会話の中に表示されます。開き直したペインは元の会話を再開し、Navide のツールも使えます。権限リクエストは先に安全チェックを通ります。Claude Code に加えて Gemini、Copilot、OpenCode も ACP ペインとして開け、会話の要約を持って別の CLI に切り替えることもできます。',
        'zh-CN': 'ACP 分格（实验功能，默认关闭）：计划、改档差异和当前模式直接画在对话里；重开后会接回原本的对话；可以使用 Navide 的工具，权限请求会先经过安全检查。除了 Claude Code，Gemini、Copilot、OpenCode 也能开成 ACP 分格，还可以带着对话摘要换成另一个 CLI。',
        'ko-KR': 'ACP pane(실험 기능, 기본값 꺼짐): 계획, 파일 변경 내용, 현재 모드가 대화 안에 표시되고, 다시 연 pane은 원래 대화를 이어 갑니다. Navide 도구도 쓸 수 있으며 권한 요청은 먼저 안전 검사를 거칩니다. Claude Code 외에 Gemini, Copilot, OpenCode도 ACP pane으로 열 수 있고, 대화 요약을 가지고 다른 CLI로 바꿀 수도 있습니다.',
        'es-ES': 'Panes ACP (experimental, desactivados por defecto): los planes, las diferencias de archivos y el modo actual se dibujan en la conversación; un pane que se vuelve a abrir retoma su conversación; y los panes pueden usar las herramientas de Navide, con las solicitudes de permiso pasando antes por la comprobación de seguridad. Además de Claude Code, Gemini, Copilot y OpenCode pueden funcionar como panes ACP, y un pane puede cambiar a otra CLI con un resumen de la conversación.',
        'fr-FR': 'Panes ACP (expérimental, désactivés par défaut) : les plans, les différences de fichiers et le mode actuel s’affichent dans la conversation ; un pane rouvert reprend sa conversation ; et les panes peuvent utiliser les outils de Navide, les demandes d’autorisation passant d’abord par le contrôle de sécurité. En plus de Claude Code, Gemini, Copilot et OpenCode peuvent fonctionner en panes ACP, et un pane peut passer à une autre CLI avec un résumé de la conversation.',
        'de-DE': 'ACP-Bereiche (experimentell, standardmäßig aus): Pläne, Dateiänderungen und der aktuelle Modus erscheinen im Gespräch; ein wieder geöffneter Bereich setzt sein Gespräch fort; und Bereiche können die Werkzeuge von Navide nutzen, wobei Berechtigungsanfragen zuerst die Sicherheitsprüfung durchlaufen. Neben Claude Code laufen auch Gemini, Copilot und OpenCode als ACP-Bereiche, und ein Bereich kann mit einer Zusammenfassung des Gesprächs zu einer anderen CLI wechseln.',
        'pt-BR': 'Panes ACP (experimental, desativados por padrão): planos, diferenças de arquivos e o modo atual aparecem na conversa; um pane reaberto retoma sua conversa; e os panes podem usar as ferramentas do Navide, com os pedidos de permissão passando antes pela verificação de segurança. Além do Claude Code, Gemini, Copilot e OpenCode podem rodar como panes ACP, e um pane pode trocar para outra CLI levando um resumo da conversa.',
        'ru-RU': 'ACP-панели (экспериментально, по умолчанию выключены): планы, изменения файлов и текущий режим показываются прямо в разговоре; открытая заново панель продолжает свой разговор; панели могут пользоваться инструментами Navide, а запросы разрешений сначала проходят проверку безопасности. Помимо Claude Code, ACP-панелями могут работать Gemini, Copilot и OpenCode, а панель может перейти на другой CLI с кратким содержанием разговора.',
        'vi-VN': 'Pane ACP (thử nghiệm, mặc định tắt): kế hoạch, thay đổi tệp và chế độ hiện tại được vẽ ngay trong cuộc trò chuyện; pane mở lại sẽ tiếp tục cuộc trò chuyện cũ; pane có thể dùng công cụ của Navide, và yêu cầu cấp quyền đi qua bước kiểm tra an toàn trước. Ngoài Claude Code, Gemini, Copilot và OpenCode cũng chạy được dưới dạng pane ACP, và pane có thể đổi sang CLI khác kèm bản tóm tắt cuộc trò chuyện.',
      },
      {
        'zh-TW': '用起來更順：語言多了「跟隨系統」；換帳號不再跳確認，正在工作的分格會先做完這一回合再換；換到自己的另一個帳號時，對話直接接著做。分格和指揮的標頭統一擺法，分格窄的時候換行顯示，不再把按鈕藏起來；通知回到右上角。',
        'en-US': 'Smoother everyday use: Language has a Follow system option; switching accounts no longer asks for confirmation, and a working pane finishes its turn before it switches; switching to another of your own accounts simply continues the conversation. Pane and commander headers share one layout and wrap in narrow panes instead of hiding buttons, and notifications are back at the top right.',
        'ja-JP': 'より快適に：言語に「システムに従う」が加わりました。アカウントの切り替えで確認が出なくなり、作業中のペインは今のターンを終えてから切り替わります。自分の別のアカウントに切り替えたときは、そのまま会話が続きます。ペインと指揮役のヘッダーは同じ並びになり、狭いペインではボタンを隠さず折り返して表示します。通知は右上に戻りました。',
        'zh-CN': '用起来更顺：语言多了“跟随系统”；换账号不再弹出确认，正在工作的分格会先做完这一回合再换；换到自己的另一个账号时，对话直接接着做。分格和指挥的标头统一摆法，分格窄的时候换行显示，不再把按钮藏起来；通知回到右上角。',
        'ko-KR': '더 매끄러운 사용: 언어에 "시스템 따르기"가 추가되었습니다. 계정을 바꿀 때 확인 창이 뜨지 않고, 작업 중인 pane은 현재 턴을 마친 뒤 전환됩니다. 내 다른 계정으로 바꾸면 대화가 그대로 이어집니다. pane과 지휘 pane의 헤더가 같은 배치를 쓰고, 좁은 pane에서는 버튼을 숨기지 않고 줄을 바꿔 표시합니다. 알림은 다시 오른쪽 위에 나타납니다.',
        'es-ES': 'Uso diario más fluido: Idioma tiene la opción Según el sistema; cambiar de cuenta ya no pide confirmación, y un pane que está trabajando termina su turno antes de cambiar; al pasar a otra de tus propias cuentas, la conversación simplemente continúa. Las cabeceras de panes y comandantes comparten un mismo diseño y, en panes estrechos, pasan a otra línea en lugar de ocultar botones; las notificaciones vuelven arriba a la derecha.',
        'fr-FR': 'Un usage quotidien plus fluide : Langue propose l’option Selon le système ; changer de compte ne demande plus de confirmation, et un pane au travail termine son tour avant de changer ; passer à un autre de vos comptes poursuit simplement la conversation. Les en-têtes des panes et des commandants partagent une même disposition et passent à la ligne dans les panes étroits au lieu de masquer des boutons ; les notifications reviennent en haut à droite.',
        'de-DE': 'Angenehmer im Alltag: Sprache bietet jetzt „Wie System“; ein Kontowechsel fragt nicht mehr nach, und ein arbeitender Bereich beendet erst seine Runde; beim Wechsel zu einem anderen eigenen Konto geht das Gespräch einfach weiter. Bereiche und Kommandanten haben dieselbe Kopfzeile, die in schmalen Bereichen umbricht, statt Schaltflächen zu verstecken, und Benachrichtigungen erscheinen wieder oben rechts.',
        'pt-BR': 'Uso diário mais tranquilo: Idioma tem a opção Seguir o sistema; trocar de conta não pede mais confirmação, e um pane trabalhando termina o turno antes de trocar; ao passar para outra conta sua, a conversa simplesmente continua. Os cabeçalhos de panes e comandantes seguem o mesmo layout e quebram linha em panes estreitos em vez de esconder botões; as notificações voltaram para o canto superior direito.',
        'ru-RU': 'Удобнее каждый день: в настройке языка появился вариант «Как в системе»; смена аккаунта больше не спрашивает подтверждения, а работающая панель сначала завершает текущий ход; при переходе на другой свой аккаунт разговор просто продолжается. Заголовки панелей и командиров устроены одинаково и в узких панелях переносятся на новую строку, а не прячут кнопки; уведомления снова появляются в правом верхнем углу.',
        'vi-VN': 'Dùng hằng ngày mượt hơn: Ngôn ngữ có thêm tùy chọn Theo hệ thống; đổi tài khoản không còn hỏi xác nhận, pane đang làm việc sẽ xong lượt hiện tại rồi mới đổi; khi chuyển sang một tài khoản khác của chính bạn, cuộc trò chuyện tiếp tục luôn. Tiêu đề của pane và pane chỉ huy dùng chung một bố cục, xuống dòng trong pane hẹp thay vì ẩn nút; thông báo trở lại góc trên bên phải.',
      },
      {
        'zh-TW': '修正：重開 Navide 後分格不再消失；開得慢的分格會自動重試，送給它的訊息會等它好了再送；分格很多時主視窗不再卡住；更新不再每 30 分鐘重新下載同一版，需要核准的外掛新版也不再每 15 分鐘重新下載；直接讀取雲端憑證檔，或選單編號後面接危險指令時，會先問你；登入帳號的 Claude 分格一定用自己的登入。',
        'en-US': 'Fixes: panes no longer vanish after restarting Navide; a slow-opening pane is retried, and messages sent to it wait until it is ready; the main window no longer freezes when many panes are open; updates no longer download the same version every 30 minutes, and a plugin update that needs your approval is no longer downloaded every 15 minutes; reading a cloud credential file directly, or a dangerous command after a menu number, now asks you first; a signed-in Claude pane always uses its own sign-in.',
        'ja-JP': '修正：Navide を再起動してもペインが消えなくなりました。開くのが遅いペインは自動で再試行され、送ったメッセージは準備ができてから届きます。ペインが多くてもメインウィンドウが固まらなくなりました。更新が同じバージョンを 30 分ごとに再ダウンロードしなくなり、承認待ちのプラグイン更新も 15 分ごとに再ダウンロードしなくなりました。クラウドの認証情報ファイルを直接読むときや、メニュー番号のあとに危険なコマンドが続くときは、先に確認します。ログイン済みの Claude ペインは常に自分のログインを使います。',
        'zh-CN': '修复：重开 Navide 后分格不再消失；开得慢的分格会自动重试，发给它的消息会等它好了再发；分格很多时主窗口不再卡住；更新不再每 30 分钟重新下载同一版，需要批准的插件新版也不再每 15 分钟重新下载；直接读取云端凭证文件，或菜单编号后面接危险命令时，会先问你；登录账号的 Claude 分格一定用自己的登录。',
        'ko-KR': '수정: Navide를 다시 시작해도 pane이 사라지지 않습니다. 늦게 열리는 pane은 자동으로 다시 시도하고, 보낸 메시지는 준비가 끝난 뒤 전달됩니다. pane이 많아도 메인 창이 멈추지 않습니다. 업데이트가 같은 버전을 30분마다 다시 내려받지 않고, 승인이 필요한 플러그인 업데이트도 15분마다 다시 내려받지 않습니다. 클라우드 자격 증명 파일을 직접 읽거나 메뉴 번호 뒤에 위험한 명령이 오면 먼저 묻습니다. 로그인한 Claude pane은 항상 자신의 로그인을 사용합니다.',
        'es-ES': 'Correcciones: los panes ya no desaparecen al reiniciar Navide; un pane que tarda en abrir se reintenta, y los mensajes que le envías esperan a que esté listo; la ventana principal ya no se congela con muchos panes abiertos; las actualizaciones ya no descargan la misma versión cada 30 minutos, y una actualización de plugin que necesita tu aprobación ya no se descarga cada 15 minutos; leer directamente un archivo de credenciales de la nube, o un comando peligroso tras un número de menú, ahora te pregunta primero; un pane de Claude con sesión iniciada siempre usa su propia sesión.',
        'fr-FR': 'Corrections : les panes ne disparaissent plus après un redémarrage de Navide ; un pane lent à s’ouvrir est relancé, et les messages qui lui sont envoyés attendent qu’il soit prêt ; la fenêtre principale ne se fige plus avec de nombreux panes ouverts ; les mises à jour ne retéléchargent plus la même version toutes les 30 minutes, et une mise à jour de plugin qui attend votre approbation n’est plus retéléchargée toutes les 15 minutes ; lire directement un fichier d’identifiants cloud, ou une commande dangereuse après un numéro de menu, vous demande d’abord ; un pane Claude connecté utilise toujours sa propre connexion.',
        'de-DE': 'Korrekturen: Bereiche verschwinden nach einem Neustart von Navide nicht mehr; ein langsam öffnender Bereich wird erneut versucht, und Nachrichten an ihn warten, bis er bereit ist; das Hauptfenster friert bei vielen offenen Bereichen nicht mehr ein; Updates laden dieselbe Version nicht mehr alle 30 Minuten neu, und ein Plugin-Update, das Ihre Genehmigung braucht, wird nicht mehr alle 15 Minuten neu geladen; das direkte Lesen einer Cloud-Anmeldedatei oder ein gefährlicher Befehl nach einer Menünummer fragt Sie jetzt zuerst; ein angemeldeter Claude-Bereich nutzt immer seine eigene Anmeldung.',
        'pt-BR': 'Correções: os panes não somem mais ao reiniciar o Navide; um pane que demora a abrir é tentado de novo, e as mensagens enviadas a ele esperam até que esteja pronto; a janela principal não trava mais com muitos panes abertos; as atualizações não baixam mais a mesma versão a cada 30 minutos, e uma atualização de plugin que precisa da sua aprovação não é mais baixada a cada 15 minutos; ler diretamente um arquivo de credenciais da nuvem, ou um comando perigoso depois de um número de menu, agora pergunta antes; um pane do Claude com login sempre usa o próprio login.',
        'ru-RU': 'Исправления: панели больше не пропадают после перезапуска Navide; медленно открывающаяся панель запускается повторно, а отправленные ей сообщения ждут, пока она будет готова; главное окно больше не зависает при множестве открытых панелей; обновления больше не скачивают ту же версию каждые 30 минут, а обновление плагина, ожидающее вашего одобрения, больше не скачивается каждые 15 минут; прямое чтение файла облачных учётных данных или опасная команда после номера пункта меню теперь сначала требуют вашего согласия; панель Claude с выполненным входом всегда использует собственный вход.',
        'vi-VN': 'Sửa lỗi: pane không còn biến mất sau khi khởi động lại Navide; pane mở chậm sẽ được thử lại, và tin nhắn gửi tới nó sẽ chờ đến khi nó sẵn sàng; cửa sổ chính không còn bị đơ khi mở nhiều pane; bản cập nhật không còn tải lại cùng một phiên bản mỗi 30 phút, và bản cập nhật plugin cần bạn duyệt không còn bị tải lại mỗi 15 phút; đọc trực tiếp tệp thông tin đăng nhập đám mây, hoặc lệnh nguy hiểm sau số mục menu, giờ sẽ hỏi bạn trước; pane Claude đã đăng nhập luôn dùng phiên đăng nhập của chính nó.',
      },
      {
        'zh-TW': '已知限制：ACP 分格只有支援的 CLI 才用得到 Navide 的工具。這一版的美化紀錄和 ACP 對話，退回 0.2.55 時看不到。Mac 在更新那一刻斷電，應用程式資料夾可能少了 Navide；資料不受影響，重新下載即可。Windows 安裝檔仍未簽章。',
        'en-US': 'Known limitations: in an ACP pane, only CLIs that support it can use Navide’s tools. Formatted view records and ACP conversations from this version are not shown after going back to 0.2.55. If a Mac loses power at the moment of an update, Navide may be missing from Applications; your data is safe, so download it again. Windows installers are still unsigned.',
        'ja-JP': '既知の制限：ACP ペインで Navide のツールを使えるのは、対応している CLI だけです。このバージョンの整形表示の記録と ACP の会話は、0.2.55 に戻すと表示されません。更新の瞬間に Mac の電源が切れると、アプリケーションフォルダから Navide が消えることがあります。データは影響を受けないので、もう一度ダウンロードしてください。Windows のインストーラーはまだ署名されていません。',
        'zh-CN': '已知限制：ACP 分格只有支持的 CLI 才用得到 Navide 的工具。这一版的美化记录和 ACP 对话，退回 0.2.55 时看不到。Mac 在更新那一刻断电，应用程序文件夹可能少了 Navide；数据不受影响，重新下载即可。Windows 安装包仍未签名。',
        'ko-KR': '알려진 제한: ACP pane에서는 지원하는 CLI만 Navide 도구를 쓸 수 있습니다. 이 버전의 서식 보기 기록과 ACP 대화는 0.2.55로 되돌리면 보이지 않습니다. 업데이트하는 순간 Mac의 전원이 꺼지면 응용 프로그램 폴더에서 Navide가 사라질 수 있습니다. 데이터는 안전하니 다시 내려받으면 됩니다. Windows 설치 파일은 아직 서명되지 않았습니다.',
        'es-ES': 'Limitaciones conocidas: en un pane ACP, solo las CLI compatibles pueden usar las herramientas de Navide. Los registros de la vista con formato y las conversaciones ACP de esta versión no se muestran si vuelves a 0.2.55. Si un Mac se queda sin corriente justo durante una actualización, puede que Navide falte en Aplicaciones; tus datos están a salvo, así que vuelve a descargarlo. Los instaladores de Windows aún no están firmados.',
        'fr-FR': 'Limites connues : dans un pane ACP, seules les CLI compatibles peuvent utiliser les outils de Navide. Les enregistrements de la vue mise en forme et les conversations ACP de cette version ne s’affichent plus après un retour à 0.2.55. Si un Mac perd l’alimentation au moment d’une mise à jour, Navide peut manquer dans Applications ; vos données ne sont pas touchées, il suffit de le retélécharger. Les installeurs Windows ne sont toujours pas signés.',
        'de-DE': 'Bekannte Einschränkungen: In einem ACP-Bereich können nur CLIs, die das unterstützen, die Werkzeuge von Navide nutzen. Aufzeichnungen der formatierten Ansicht und ACP-Gespräche aus dieser Version werden nach einer Rückkehr zu 0.2.55 nicht angezeigt. Verliert ein Mac genau während eines Updates den Strom, fehlt Navide möglicherweise im Ordner „Programme“; Ihre Daten sind sicher, laden Sie es einfach erneut herunter. Die Windows-Installer sind noch nicht signiert.',
        'pt-BR': 'Limitações conhecidas: em um pane ACP, só as CLIs compatíveis podem usar as ferramentas do Navide. Os registros da visualização formatada e as conversas ACP desta versão não aparecem se você voltar para a 0.2.55. Se um Mac perder energia no momento de uma atualização, o Navide pode sumir de Aplicativos; seus dados estão seguros, basta baixá-lo de novo. Os instaladores do Windows ainda não são assinados.',
        'ru-RU': 'Известные ограничения: в ACP-панели инструментами Navide могут пользоваться только CLI, которые это поддерживают. Записи форматированного вида и ACP-разговоры из этой версии не отображаются после возврата на 0.2.55. Если Mac обесточится в момент обновления, Navide может пропасть из папки «Программы»; данные не пострадают, просто скачайте его снова. Установщики для Windows пока не подписаны.',
        'vi-VN': 'Hạn chế đã biết: trong pane ACP, chỉ những CLI có hỗ trợ mới dùng được công cụ của Navide. Bản ghi của chế độ xem định dạng và cuộc trò chuyện ACP từ phiên bản này sẽ không hiện khi quay về 0.2.55. Nếu máy Mac mất điện đúng lúc cập nhật, Navide có thể biến mất khỏi thư mục Ứng dụng; dữ liệu vẫn an toàn, chỉ cần tải lại. Bộ cài Windows vẫn chưa được ký.',
      },
    ],
  },
  {
    version: '0.2.55',
    videos: [
      { url: 'https://youtu.be/__TCHeNGWFM', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/t1i1zi21AEM', kind: 'shorts' },
    ],
    title: {
      'zh-TW': '安裝任何版本、依工作類型自動挑 CLI、更多 CLI 可用 API 金鑰、切換帳號不再卡住',
      'en-US': 'Install Any Version, the Right CLI for Each Kind of Work, API Keys for More CLIs and Smoother Account Switching',
      'ja-JP': '任意のバージョンをインストール、作業の種類ごとに CLI を自動選択、より多くの CLI で API キー、止まらないアカウント切り替え',
      'zh-CN': '安装任意版本、按工作类型自动挑 CLI、更多 CLI 可用 API 密钥、切换账号不再卡住',
      'ko-KR': '원하는 버전 설치, 작업 종류별 CLI 자동 선택, 더 많은 CLI에서 API 키, 멈추지 않는 계정 전환',
      'es-ES': 'Instala cualquier versión, la CLI adecuada para cada tipo de trabajo, claves de API para más CLI y cambios de cuenta sin atascos',
      'fr-FR': 'Installez n’importe quelle version, la bonne CLI pour chaque type de travail, des clés d’API pour plus de CLI et des changements de compte sans blocage',
      'de-DE': 'Jede Version installieren, die passende CLI für jede Art von Arbeit, API-Schlüssel für mehr CLIs und Kontowechsel ohne Hänger',
      'pt-BR': 'Instale qualquer versão, a CLI certa para cada tipo de trabalho, chaves de API para mais CLIs e troca de conta sem travar',
      'ru-RU': 'Установка любой версии, подходящий CLI для каждого вида работы, API-ключи для новых CLI и переключение аккаунтов без зависаний',
      'vi-VN': 'Cài bất kỳ phiên bản nào, tự chọn CLI theo loại công việc, thêm CLI dùng được khóa API và chuyển tài khoản không còn bị kẹt',
    },
    highlights: [
      {
        'zh-TW': '安裝其他版本：在「設定 → 更新 → 安裝其他版本」可以安裝任何已發佈的版本。切換前會先完整備份，之後更新回來時，一鍵就能接回切換前的狀態。',
        'en-US': 'Install another version: Settings → Updates → Install another version installs any released version. Navide makes a full backup before it switches, and when you update back, one click brings back where you left off.',
        'ja-JP': 'ほかのバージョンをインストール：「設定 → 更新 → ほかのバージョンをインストール」から、公開済みの任意のバージョンをインストールできます。切り替える前に完全なバックアップを取り、あとで更新して戻すときはワンクリックで切り替え前の状態に戻せます。',
        'zh-CN': '安装其他版本：在“设置 → 更新 → 安装其他版本”可以安装任何已发布的版本。切换前会先完整备份，之后更新回来时，一键就能接回切换前的状态。',
        'ko-KR': '다른 버전 설치: 설정 → 업데이트 → 다른 버전 설치에서 공개된 어떤 버전이든 설치할 수 있습니다. 전환하기 전에 전체 백업을 만들고, 나중에 다시 업데이트하면 클릭 한 번으로 전환 전 상태로 돌아갑니다.',
        'es-ES': 'Instalar otra versión: Ajustes → Actualizaciones → Instalar otra versión instala cualquier versión publicada. Navide hace una copia de seguridad completa antes de cambiar y, cuando vuelves a actualizar, un clic te devuelve a donde lo dejaste.',
        'fr-FR': 'Installer une autre version : Réglages → Mises à jour → Installer une autre version installe n’importe quelle version publiée. Navide fait une sauvegarde complète avant de changer, et quand vous remettez à jour, un clic vous ramène là où vous en étiez.',
        'de-DE': 'Andere Version installieren: Einstellungen → Aktualisierungen → Andere Version installieren installiert jede veröffentlichte Version. Navide legt vor dem Wechsel eine vollständige Sicherung an, und wenn Sie wieder aktualisieren, bringt Sie ein Klick dorthin zurück, wo Sie aufgehört haben.',
        'pt-BR': 'Instalar outra versão: Configurações → Atualizações → Instalar outra versão instala qualquer versão publicada. O Navide faz um backup completo antes de trocar e, quando você atualiza de volta, um clique traz tudo de volta para onde você parou.',
        'ru-RU': 'Установить другую версию: «Настройки → Обновления → Установить другую версию» устанавливает любую опубликованную версию. Перед переключением Navide делает полную резервную копию, а когда вы обновитесь обратно, одним щелчком вернёт всё как было.',
        'vi-VN': 'Cài phiên bản khác: Cài đặt → Cập nhật → Cài phiên bản khác cài được bất kỳ phiên bản đã phát hành nào. Navide sao lưu đầy đủ trước khi chuyển, và khi bạn cập nhật trở lại, một cú nhấp sẽ đưa mọi thứ về như lúc trước.',
      },
      {
        'zh-TW': '依工作類型挑 CLI：替每種工作排好要用哪個 CLI、模型和帳號，開分格時會自動用第一個能用的；排在前面的不能用時改用下一個，並通知你。',
        'en-US': 'The right CLI for each kind of work: list the CLI, model and account each kind of work should use, and new panes open on the first one that can be used. When it cannot, Navide moves to the next one and tells you.',
        'ja-JP': '作業の種類ごとに CLI を選択：作業の種類ごとに使う CLI、モデル、アカウントを順に並べておくと、ペインを開くときに使える最初のものが自動で選ばれます。使えないときは次の候補に切り替え、お知らせします。',
        'zh-CN': '按工作类型挑 CLI：为每种工作排好要用哪个 CLI、模型和账号，开分格时会自动用第一个能用的；排在前面的不能用时改用下一个，并通知你。',
        'ko-KR': '작업 종류별 CLI 선택: 작업 종류마다 사용할 CLI, 모델, 계정을 순서대로 정해 두면 pane을 열 때 사용할 수 있는 첫 번째 항목이 자동으로 선택됩니다. 사용할 수 없으면 다음 항목으로 넘어가고 알려 줍니다.',
        'es-ES': 'La CLI adecuada para cada tipo de trabajo: indica qué CLI, modelo y cuenta usa cada tipo de trabajo, y los panes nuevos se abren con la primera opción disponible. Si no se puede usar, Navide pasa a la siguiente y te avisa.',
        'fr-FR': 'La bonne CLI pour chaque type de travail : indiquez la CLI, le modèle et le compte que chaque type de travail doit utiliser, et les nouveaux panes s’ouvrent sur la première option utilisable. Si elle ne l’est pas, Navide passe à la suivante et vous prévient.',
        'de-DE': 'Die passende CLI für jede Art von Arbeit: Legen Sie fest, welche CLI, welches Modell und welches Konto jede Art von Arbeit nutzt; neue Bereiche öffnen sich mit der ersten verfügbaren Option. Ist sie nicht nutzbar, wechselt Navide zur nächsten und sagt Ihnen Bescheid.',
        'pt-BR': 'A CLI certa para cada tipo de trabalho: defina qual CLI, modelo e conta cada tipo de trabalho usa, e novos panes abrem na primeira opção disponível. Quando ela não pode ser usada, o Navide passa para a próxima e avisa você.',
        'ru-RU': 'Подходящий CLI для каждого вида работы: укажите, какой CLI, модель и аккаунт использовать для каждого вида работы, и новые панели откроются с первым доступным вариантом. Если он недоступен, Navide перейдёт к следующему и сообщит вам.',
        'vi-VN': 'Chọn CLI theo loại công việc: sắp sẵn CLI, mô hình và tài khoản cho từng loại công việc, pane mới sẽ mở bằng lựa chọn đầu tiên dùng được. Khi lựa chọn đó không dùng được, Navide chuyển sang lựa chọn kế tiếp và báo cho bạn.',
      },
      {
        'zh-TW': '更多 CLI 可用 API 金鑰：Grok、Kimi、Cursor、OpenCode、Aider、Qwen 等 16 家 CLI 可以用 API 金鑰登入，開分格時可以選要用哪個帳號。',
        'en-US': 'API keys for more CLIs: 16 more CLIs, including Grok, Kimi, Cursor, OpenCode, Aider and Qwen, can run on an API key, and you pick the account when you open a pane.',
        'ja-JP': 'より多くの CLI で API キー：Grok、Kimi、Cursor、OpenCode、Aider、Qwen など 16 の CLI が API キーで使えるようになり、ペインを開くときにアカウントを選べます。',
        'zh-CN': '更多 CLI 可用 API 密钥：Grok、Kimi、Cursor、OpenCode、Aider、Qwen 等 16 家 CLI 可以用 API 密钥登录，开分格时可以选要用哪个账号。',
        'ko-KR': '더 많은 CLI에서 API 키: Grok, Kimi, Cursor, OpenCode, Aider, Qwen 등 16개 CLI를 API 키로 사용할 수 있고, pane을 열 때 계정을 고를 수 있습니다.',
        'es-ES': 'Claves de API para más CLI: 16 CLI más, entre ellas Grok, Kimi, Cursor, OpenCode, Aider y Qwen, pueden funcionar con una clave de API, y eliges la cuenta al abrir un pane.',
        'fr-FR': 'Des clés d’API pour plus de CLI : 16 CLI de plus, dont Grok, Kimi, Cursor, OpenCode, Aider et Qwen, peuvent fonctionner avec une clé d’API, et vous choisissez le compte à l’ouverture d’un pane.',
        'de-DE': 'API-Schlüssel für mehr CLIs: 16 weitere CLIs, darunter Grok, Kimi, Cursor, OpenCode, Aider und Qwen, laufen mit einem API-Schlüssel, und Sie wählen das Konto beim Öffnen eines Bereichs.',
        'pt-BR': 'Chaves de API para mais CLIs: mais 16 CLIs, entre elas Grok, Kimi, Cursor, OpenCode, Aider e Qwen, podem rodar com uma chave de API, e você escolhe a conta ao abrir um pane.',
        'ru-RU': 'API-ключи для новых CLI: ещё 16 CLI, включая Grok, Kimi, Cursor, OpenCode, Aider и Qwen, работают с API-ключом, а аккаунт выбирается при открытии панели.',
        'vi-VN': 'Thêm CLI dùng được khóa API: thêm 16 CLI, gồm Grok, Kimi, Cursor, OpenCode, Aider và Qwen, có thể chạy bằng khóa API, và bạn chọn tài khoản khi mở pane.',
      },
      {
        'zh-TW': '分格急救與原地換 CLI：一次檢查所有分格，卡住、CLI 已經退出或漏了訊息的分格，一鍵就能接回原本的對話。指揮可以原地換 CLI 或帳號，名字、角色和交接內容都會跟著過去。',
        'en-US': 'Pane rescue and in-place switching: check every pane at once, and bring a stuck pane, an exited CLI or a pane that missed messages back to its conversation in one click. A commander can switch its CLI or account in place, keeping its name, role and handoff.',
        'ja-JP': 'ペインの救出とその場での切り替え：すべてのペインを一度に点検し、止まったペイン、CLI が終了したペイン、メッセージを取りこぼしたペインをワンクリックで元の会話に戻せます。指揮役はその場で CLI やアカウントを切り替えられ、名前、役割、引き継ぎ内容もそのまま引き継がれます。',
        'zh-CN': '分格急救与原地换 CLI：一次检查所有分格，卡住、CLI 已经退出或漏了消息的分格，一键就能接回原本的对话。指挥可以原地换 CLI 或账号，名字、角色和交接内容都会跟着过去。',
        'ko-KR': 'pane 복구와 그 자리에서 전환: 모든 pane을 한 번에 점검하고, 멈춘 pane, CLI가 종료된 pane, 메시지를 놓친 pane을 클릭 한 번으로 원래 대화에 다시 연결합니다. 지휘 pane은 그 자리에서 CLI나 계정을 바꿀 수 있고, 이름, 역할, 인수인계 내용이 그대로 따라갑니다.',
        'es-ES': 'Rescate de panes y cambio en el sitio: revisa todos los panes a la vez y devuelve a su conversación, con un clic, un pane atascado, una CLI que se cerró o un pane que perdió mensajes. Un comandante puede cambiar de CLI o de cuenta en el sitio, conservando su nombre, su rol y su traspaso.',
        'fr-FR': 'Secours des panes et changement sur place : vérifiez tous les panes d’un coup et ramenez à sa conversation, en un clic, un pane bloqué, une CLI qui s’est arrêtée ou un pane qui a manqué des messages. Un commandant peut changer de CLI ou de compte sur place, en gardant son nom, son rôle et sa passation.',
        'de-DE': 'Bereichsrettung und Wechsel an Ort und Stelle: Prüfen Sie alle Bereiche auf einmal und holen Sie einen hängenden Bereich, eine beendete CLI oder einen Bereich mit verpassten Nachrichten mit einem Klick in sein Gespräch zurück. Ein Kommandant kann seine CLI oder sein Konto an Ort und Stelle wechseln und behält Namen, Rolle und Übergabe.',
        'pt-BR': 'Resgate de panes e troca no lugar: verifique todos os panes de uma vez e traga de volta à conversa, com um clique, um pane travado, uma CLI que saiu ou um pane que perdeu mensagens. Um comandante pode trocar de CLI ou de conta no lugar, mantendo nome, papel e passagem de trabalho.',
        'ru-RU': 'Спасение панелей и переключение на месте: проверьте все панели сразу и одним щелчком верните к своему разговору зависшую панель, панель с завершившимся CLI или панель, пропустившую сообщения. Командир может сменить CLI или аккаунт на месте, сохранив имя, роль и передачу дел.',
        'vi-VN': 'Cứu pane và đổi ngay tại chỗ: kiểm tra mọi pane cùng lúc, và chỉ với một cú nhấp đưa pane bị kẹt, pane có CLI đã thoát hoặc pane bị sót tin nhắn trở lại cuộc trò chuyện cũ. Pane chỉ huy có thể đổi CLI hoặc tài khoản ngay tại chỗ, giữ nguyên tên, vai trò và nội dung bàn giao.',
      },
      {
        'zh-TW': '修正與改善：額度用完自動切換帳號時，分格不再卡住或誤判用完，切換後會逐格確認有沒有接回；換帳號後不再停在「這段對話屬於另一個帳號」，會複製到目前帳號接著做；閒置回收不再收掉還在工作或有未送出文字的分格；App 重開後，還沒送出的訊息會保留；Windows 上開關很多分格不再越來越吃資源。你從 Telegram 或 App 送的訊息會排在 agent 訊息前面，窄分格的標題列也看得到額度和名稱。',
        'en-US': 'Fixes and improvements: automatic account switching no longer leaves panes stuck or mistakes an account for used up, and each pane is checked after a switch; after switching accounts, panes no longer stop at "This session belongs to another account" and carry on in the current account; idle reclaim no longer closes panes that are working or hold unsent text; unsent messages are kept when the app restarts; and on Windows, opening and closing many panes no longer uses more and more resources. Messages you send from Telegram or the app go ahead of agent messages, and narrow panes keep usage and the pane name visible in their title bar.',
        'ja-JP': '修正と改善：使用量の上限でアカウントが自動で切り替わるとき、ペインが止まったり上限に達したと誤判定したりしなくなり、切り替え後はペインごとに再接続を確認します。アカウントを切り替えたあと「このセッションは別のアカウントのものです」で止まらず、現在のアカウントで続きを実行します。アイドル回収は、作業中のペインや未送信の文字があるペインを閉じなくなりました。アプリを再起動しても未送信のメッセージは残ります。Windows でペインを何度も開閉しても、リソース使用量が増え続けなくなりました。Telegram やアプリから送ったメッセージはエージェントのメッセージより先に届き、狭いペインでもタイトルバーに使用量と名前が表示されます。',
        'zh-CN': '修复与改进：额度用完自动切换账号时，分格不再卡住或误判用完，切换后会逐格确认有没有接回；换账号后不再停在“这段对话属于另一个账号”，会复制到当前账号接着做；闲置回收不再收掉还在工作或有未发送文字的分格；App 重开后，还没发送的消息会保留；Windows 上开关很多分格不再越来越占资源。你从 Telegram 或 App 发的消息会排在 agent 消息前面，窄分格的标题栏也看得到额度和名称。',
        'ko-KR': '수정 및 개선: 사용량 한도로 계정이 자동 전환될 때 pane이 멈추거나 한도에 도달했다고 잘못 판단하지 않으며, 전환 후 pane마다 다시 연결됐는지 확인합니다. 계정을 바꾼 뒤 "이 세션은 다른 계정에 속합니다"에서 멈추지 않고 현재 계정으로 이어서 작업합니다. 유휴 회수는 작업 중이거나 보내지 않은 글이 있는 pane을 닫지 않습니다. 앱을 다시 시작해도 보내지 않은 메시지가 남아 있습니다. Windows에서 pane을 많이 열고 닫아도 리소스 사용량이 계속 늘지 않습니다. Telegram이나 앱에서 보낸 메시지는 에이전트 메시지보다 먼저 전달되고, 좁은 pane에서도 제목 표시줄에 사용량과 이름이 보입니다.',
        'es-ES': 'Correcciones y mejoras: el cambio automático de cuenta ya no deja panes atascados ni da una cuenta por agotada por error, y tras cada cambio se comprueba cada pane; tras cambiar de cuenta, los panes ya no se quedan en "Esta sesión pertenece a otra cuenta" y continúan en la cuenta actual; la recuperación por inactividad ya no cierra panes que están trabajando o tienen texto sin enviar; los mensajes sin enviar se conservan al reiniciar la app; y en Windows, abrir y cerrar muchos panes ya no consume cada vez más recursos. Los mensajes que envías desde Telegram o la app van por delante de los de los agentes, y los panes estrechos muestran el uso y el nombre en su barra de título.',
        'fr-FR': 'Corrections et améliorations : le changement automatique de compte ne bloque plus les panes et ne croit plus à tort un compte épuisé, et chaque pane est vérifié après un changement ; après un changement de compte, les panes ne s’arrêtent plus sur « Cette session appartient à un autre compte » et continuent sur le compte actuel ; la récupération des panes inactifs ne ferme plus ceux qui travaillent ou contiennent du texte non envoyé ; les messages non envoyés sont conservés au redémarrage de l’application ; et sous Windows, ouvrir et fermer de nombreux panes ne consomme plus de plus en plus de ressources. Les messages que vous envoyez depuis Telegram ou l’application passent avant ceux des agents, et les panes étroits gardent l’utilisation et le nom visibles dans leur barre de titre.',
        'de-DE': 'Korrekturen und Verbesserungen: Der automatische Kontowechsel lässt Bereiche nicht mehr hängen und hält ein Konto nicht mehr fälschlich für aufgebraucht, und nach einem Wechsel wird jeder Bereich geprüft; nach einem Kontowechsel bleiben Bereiche nicht mehr bei „Diese Sitzung gehört zu einem anderen Konto“ stehen und machen im aktuellen Konto weiter; die Leerlauf-Rückgewinnung schließt keine Bereiche mehr, die arbeiten oder ungesendeten Text enthalten; ungesendete Nachrichten bleiben beim Neustart der App erhalten; und unter Windows verbraucht das Öffnen und Schließen vieler Bereiche nicht mehr immer mehr Ressourcen. Nachrichten, die Sie aus Telegram oder der App senden, gehen vor Agent-Nachrichten, und schmale Bereiche zeigen Nutzung und Namen in ihrer Titelleiste.',
        'pt-BR': 'Correções e melhorias: a troca automática de conta não deixa mais panes travados nem dá uma conta como esgotada por engano, e cada pane é verificado após a troca; depois de trocar de conta, os panes não param mais em "Esta sessão pertence a outra conta" e continuam na conta atual; a recuperação por inatividade não fecha mais panes que estão trabalhando ou têm texto não enviado; mensagens não enviadas são mantidas quando o app reinicia; e no Windows, abrir e fechar muitos panes não consome mais cada vez mais recursos. As mensagens que você envia pelo Telegram ou pelo app passam na frente das mensagens dos agentes, e panes estreitos mostram o uso e o nome na barra de título.',
        'ru-RU': 'Исправления и улучшения: автоматическое переключение аккаунтов больше не оставляет панели зависшими и не считает аккаунт исчерпанным по ошибке, а после переключения проверяется каждая панель; после смены аккаунта панели больше не останавливаются на «Этот сеанс принадлежит другому аккаунту» и продолжают в текущем аккаунте; освобождение неактивных панелей больше не закрывает работающие панели и панели с неотправленным текстом; неотправленные сообщения сохраняются при перезапуске приложения; а в Windows открытие и закрытие множества панелей больше не расходует всё больше ресурсов. Сообщения, которые вы отправляете из Telegram или приложения, идут раньше сообщений агентов, а узкие панели показывают использование и имя в строке заголовка.',
        'vi-VN': 'Sửa lỗi và cải thiện: tự chuyển tài khoản không còn làm pane bị kẹt hay nhầm tài khoản là đã hết hạn mức, và sau khi chuyển, từng pane đều được kiểm tra; sau khi đổi tài khoản, pane không còn dừng ở "Phiên này thuộc về tài khoản khác" mà tiếp tục trên tài khoản hiện tại; thu hồi khi rảnh không còn đóng pane đang làm việc hoặc còn chữ chưa gửi; tin nhắn chưa gửi được giữ lại khi ứng dụng khởi động lại; và trên Windows, mở đóng nhiều pane không còn ngày càng tốn tài nguyên. Tin nhắn bạn gửi từ Telegram hoặc ứng dụng được xếp trước tin nhắn của agent, và pane hẹp vẫn hiện hạn mức và tên trên thanh tiêu đề.',
      },
      {
        'zh-TW': '已知限制：Mac 在換版的那一刻斷電，應用程式資料夾可能少了 Navide；資料不受影響，重新下載安裝即可。Antigravity 和另外幾家 CLI 的美化檢視，讀不到開分格之前的對話歷史。如果你在 ~/.claude/settings.json 的 env 放了 ANTHROPIC_AUTH_TOKEN，登入帳號的 Claude 分格也會改用這個 token。',
        'en-US': 'Known limitations: if a Mac loses power at the moment Navide swaps versions, Navide may be missing from Applications; your data is safe, so download it again. The Formatted view of Antigravity and a few other CLIs cannot show the history from before the pane opened. With ANTHROPIC_AUTH_TOKEN in the env of ~/.claude/settings.json, Claude panes on a signed-in account also use that token.',
        'ja-JP': '既知の制限：Mac がバージョンを切り替える瞬間に電源が切れると、アプリケーションフォルダから Navide が消えることがあります。データは影響を受けないので、もう一度ダウンロードしてください。Antigravity とほかのいくつかの CLI の整形表示では、ペインを開く前の会話履歴を表示できません。~/.claude/settings.json の env に ANTHROPIC_AUTH_TOKEN があると、ログイン済みアカウントの Claude ペインもそのトークンを使います。',
        'zh-CN': '已知限制：Mac 在换版的那一刻断电，应用程序文件夹可能少了 Navide；数据不受影响，重新下载安装即可。Antigravity 和另外几家 CLI 的美化视图，读不到开分格之前的对话历史。如果你在 ~/.claude/settings.json 的 env 放了 ANTHROPIC_AUTH_TOKEN，登录账号的 Claude 分格也会改用这个 token。',
        'ko-KR': '알려진 제한: Navide가 버전을 바꾸는 순간 Mac의 전원이 꺼지면 응용 프로그램 폴더에서 Navide가 사라질 수 있습니다. 데이터는 안전하니 다시 내려받으면 됩니다. Antigravity와 몇몇 다른 CLI의 서식 보기에서는 pane을 열기 전의 대화 기록을 볼 수 없습니다. ~/.claude/settings.json의 env에 ANTHROPIC_AUTH_TOKEN이 있으면 로그인한 계정의 Claude pane도 그 토큰을 사용합니다.',
        'es-ES': 'Limitaciones conocidas: si un Mac se queda sin corriente justo cuando Navide cambia de versión, puede que Navide falte en Aplicaciones; tus datos están a salvo, así que vuelve a descargarlo. La vista con formato de Antigravity y de algunas otras CLI no puede mostrar el historial anterior a la apertura del pane. Con ANTHROPIC_AUTH_TOKEN en el env de ~/.claude/settings.json, los panes de Claude con una cuenta iniciada también usan ese token.',
        'fr-FR': 'Limites connues : si un Mac perd l’alimentation au moment où Navide change de version, Navide peut manquer dans Applications ; vos données ne sont pas touchées, il suffit de le retélécharger. La vue mise en forme d’Antigravity et de quelques autres CLI ne peut pas afficher l’historique antérieur à l’ouverture du pane. Avec ANTHROPIC_AUTH_TOKEN dans l’env de ~/.claude/settings.json, les panes Claude d’un compte connecté utilisent aussi ce jeton.',
        'de-DE': 'Bekannte Einschränkungen: Verliert ein Mac genau beim Versionswechsel den Strom, fehlt Navide möglicherweise im Ordner „Programme“; Ihre Daten sind sicher, laden Sie es einfach erneut herunter. Die formatierte Ansicht von Antigravity und einigen anderen CLIs kann den Verlauf von vor dem Öffnen des Bereichs nicht anzeigen. Steht ANTHROPIC_AUTH_TOKEN im env von ~/.claude/settings.json, verwenden auch Claude-Bereiche mit angemeldetem Konto dieses Token.',
        'pt-BR': 'Limitações conhecidas: se um Mac perder energia no momento em que o Navide troca de versão, o Navide pode sumir de Aplicativos; seus dados estão seguros, basta baixá-lo de novo. A visualização formatada do Antigravity e de algumas outras CLIs não mostra o histórico de antes de o pane ser aberto. Com ANTHROPIC_AUTH_TOKEN no env de ~/.claude/settings.json, panes do Claude com uma conta conectada também usam esse token.',
        'ru-RU': 'Известные ограничения: если Mac обесточится в момент смены версии, Navide может пропасть из папки «Программы»; данные не пострадают, просто скачайте его снова. Форматированный вид Antigravity и ещё нескольких CLI не показывает историю до открытия панели. Если в env файла ~/.claude/settings.json задан ANTHROPIC_AUTH_TOKEN, панели Claude с выполненным входом тоже используют этот токен.',
        'vi-VN': 'Hạn chế đã biết: nếu máy Mac mất điện đúng lúc Navide đổi phiên bản, Navide có thể biến mất khỏi thư mục Ứng dụng; dữ liệu vẫn an toàn, chỉ cần tải lại. Chế độ xem định dạng của Antigravity và vài CLI khác không hiện được lịch sử trước khi mở pane. Khi env trong ~/.claude/settings.json có ANTHROPIC_AUTH_TOKEN, pane Claude của tài khoản đã đăng nhập cũng dùng token đó.',
      },
    ],
  },
  {
    version: '0.2.54',
    videos: [
      { url: 'https://youtu.be/3fI8DI371hY', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/lazZB5F51D4', kind: 'shorts' },
    ],
    title: {
      'zh-TW': 'agent 幫你改設定、低磁碟提醒、排程可設結束日、Windows 忙碌時更穩定',
      'en-US': 'Agents Change Settings for You, a Low Disk Alert, Schedules That End and a Steadier Windows',
      'ja-JP': 'エージェントが設定を変更、ディスク残量の警告、終了日つきのスケジュール、混雑時も安定する Windows',
      'zh-CN': 'agent 帮你改设置、低磁盘提醒、计划任务可设结束日、Windows 繁忙时更稳定',
      'ko-KR': '에이전트가 설정 변경, 디스크 부족 알림, 종료일 있는 예약, 바쁠 때도 안정적인 Windows',
      'es-ES': 'Los agentes cambian ajustes por ti, aviso de poco espacio en disco, programaciones con fin y un Windows más estable',
      'fr-FR': 'Les agents modifient vos réglages, alerte d’espace disque, planifications avec date de fin et un Windows plus stable',
      'de-DE': 'Agenten ändern Einstellungen für Sie, Warnung bei wenig Speicherplatz, Zeitpläne mit Ende und ein stabileres Windows',
      'pt-BR': 'Agentes mudam configurações por você, alerta de pouco espaço em disco, agendamentos com fim e um Windows mais estável',
      'ru-RU': 'Агенты меняют настройки за вас, предупреждение о нехватке места, расписания с датой окончания и более стабильная Windows',
      'vi-VN': 'Agent đổi cài đặt giúp bạn, cảnh báo ổ đĩa sắp đầy, lịch chạy có ngày kết thúc và Windows ổn định hơn',
    },
    highlights: [
      {
        'zh-TW': '請 agent 幫你改設定：agent 分格現在可以讀取和修改 Navide 的設定。影響小的設定會直接改好，每個主視窗都會顯示改了什麼，並附「復原」按鈕；其他設定會在主視窗跳出確認，你核准之前什麼都不會變。信任、配對、金鑰和略過權限確認的開關，agent 完全碰不到。',
        'en-US': 'Ask an agent to change a setting: an agent pane can now read and change Navide’s settings. Low-risk settings change at once, and every main window shows what changed with an Undo button; anything else asks in the main window, and nothing changes until you approve. Trust, pairing, keys and the skip-permissions switch stay out of an agent’s reach.',
        'ja-JP': 'エージェントに設定の変更を頼めるように：エージェントのペインが Navide の設定を読み書きできるようになりました。影響の小さい設定はすぐに変わり、各メインウィンドウに変更内容と「元に戻す」ボタンが表示されます。それ以外の設定はメインウィンドウで確認が表示され、あなたが承認するまで何も変わりません。信頼、ペアリング、キー、権限確認をスキップするスイッチには、エージェントは一切触れられません。',
        'zh-CN': '请 agent 帮你改设置：agent 分格现在可以读取和修改 Navide 的设置。影响小的设置会直接改好，每个主窗口都会显示改了什么，并附“撤销”按钮；其他设置会在主窗口弹出确认，你批准之前什么都不会变。信任、配对、密钥和跳过权限确认的开关，agent 完全碰不到。',
        'ko-KR': '에이전트에게 설정 변경 요청: 이제 에이전트 pane이 Navide 설정을 읽고 바꿀 수 있습니다. 영향이 작은 설정은 바로 바뀌고, 모든 메인 창에 바뀐 내용과 실행 취소 버튼이 표시됩니다. 그 밖의 설정은 메인 창에서 확인을 요청하며, 승인하기 전에는 아무것도 바뀌지 않습니다. 신뢰, 페어링, 키, 권한 확인 건너뛰기 스위치는 에이전트가 전혀 건드릴 수 없습니다.',
        'es-ES': 'Pide a un agente que cambie un ajuste: un pane de agente ya puede leer y cambiar los ajustes de Navide. Los ajustes de poco riesgo cambian al momento, y cada ventana principal muestra qué cambió con un botón Deshacer; el resto pide confirmación en la ventana principal y nada cambia hasta que lo apruebes. La confianza, el emparejamiento, las claves y el interruptor para omitir permisos quedan fuera del alcance de un agente.',
        'fr-FR': 'Demandez à un agent de modifier un réglage : un pane d’agent peut désormais lire et modifier les réglages de Navide. Les réglages sans grand risque changent aussitôt, et chaque fenêtre principale affiche ce qui a changé avec un bouton Annuler ; pour les autres, une confirmation s’ouvre dans la fenêtre principale et rien ne change avant votre accord. La confiance, l’appairage, les clés et l’interrupteur qui ignore les autorisations restent hors de portée des agents.',
        'de-DE': 'Einen Agenten eine Einstellung ändern lassen: Ein Agent-Bereich kann jetzt die Einstellungen von Navide lesen und ändern. Unkritische Einstellungen ändern sich sofort, und jedes Hauptfenster zeigt, was sich geändert hat, mit einer Schaltfläche Rückgängig; alles andere fragt im Hauptfenster nach, und nichts ändert sich, bevor Sie zustimmen. Vertrauen, Kopplung, Schlüssel und der Schalter zum Überspringen von Berechtigungen bleiben für Agenten unerreichbar.',
        'pt-BR': 'Peça a um agente para mudar uma configuração: um pane de agente agora pode ler e mudar as configurações do Navide. Configurações de baixo risco mudam na hora, e cada janela principal mostra o que mudou com um botão Desfazer; as demais pedem confirmação na janela principal, e nada muda até você aprovar. Confiança, pareamento, chaves e a opção de pular permissões ficam fora do alcance dos agentes.',
        'ru-RU': 'Попросите агента изменить настройку: панель агента теперь может читать и менять настройки Navide. Безопасные настройки меняются сразу, и каждое главное окно показывает, что изменилось, с кнопкой «Отменить»; для остальных в главном окне открывается подтверждение, и ничего не меняется, пока вы не одобрите. Доверие, сопряжение, ключи и переключатель пропуска разрешений агенту недоступны.',
        'vi-VN': 'Nhờ agent đổi cài đặt: pane agent giờ có thể đọc và đổi cài đặt của Navide. Cài đặt ít rủi ro được đổi ngay, và mọi cửa sổ chính hiện điều đã đổi kèm nút Hoàn tác; các cài đặt khác sẽ hỏi xác nhận trong cửa sổ chính và không có gì thay đổi cho đến khi bạn đồng ý. Độ tin cậy, ghép nối, khóa và công tắc bỏ qua xác nhận quyền nằm ngoài tầm với của agent.',
      },
      {
        'zh-TW': '低磁碟空間提醒：分格工作區所在的磁碟或暫存資料夾的可用空間低於門檻（預設 10 GB，可在「設定 → 一般 → 資源限制」調整或關閉）時，Navide 會在主視窗和主 bot 的聊天裡通知你，並列出長得最多的暫存資料夾。它只提醒，不會刪除或暫停任何東西。',
        'en-US': 'Low disk space alert: when the disk holding a pane’s workspace or your temp folder drops below a free-space threshold (10 GB by default, adjustable or off in Settings → General → Resource limits), Navide tells you in the main window and in the main bot’s chats, with the temp folders that grew the most. It only warns: nothing is deleted or paused.',
        'ja-JP': 'ディスク残量の警告：ペインのワークスペースや一時フォルダがあるディスクの空き容量がしきい値（既定は 10 GB。「設定 → 一般 → リソース制限」で変更またはオフにできます）を下回ると、Navide がメインウィンドウとメイン bot のチャットで知らせ、増えた一時フォルダを示します。警告するだけで、何も削除・一時停止しません。',
        'zh-CN': '低磁盘空间提醒：分格工作区所在的磁盘或临时文件夹的可用空间低于阈值（默认 10 GB，可在“设置 → 一般 → 资源限制”调整或关闭）时，Navide 会在主窗口和主 bot 的聊天里通知你，并列出增长最多的临时文件夹。它只提醒，不会删除或暂停任何东西。',
        'ko-KR': '디스크 공간 부족 알림: pane 워크스페이스나 임시 폴더가 있는 디스크의 여유 공간이 기준(기본 10 GB, 설정 → 일반 → 리소스 제한에서 조정하거나 끌 수 있음) 아래로 내려가면, Navide가 메인 창과 메인 bot의 채팅에서 알리고 가장 많이 커진 임시 폴더를 보여 줍니다. 알리기만 할 뿐 아무것도 지우거나 멈추지 않습니다.',
        'es-ES': 'Aviso de poco espacio en disco: cuando el disco con el espacio de trabajo de un pane o tu carpeta temporal baja de un umbral de espacio libre (10 GB por defecto, ajustable o desactivable en Ajustes → General → Límites de recursos), Navide te avisa en la ventana principal y en los chats del bot principal, con las carpetas temporales que más crecieron. Solo avisa: no borra ni pausa nada.',
        'fr-FR': 'Alerte d’espace disque faible : quand le disque qui contient l’espace de travail d’un pane ou votre dossier temporaire passe sous un seuil d’espace libre (10 Go par défaut, réglable ou désactivable dans Réglages → Général → Limites de ressources), Navide vous prévient dans la fenêtre principale et dans les discussions du bot principal, en citant les dossiers temporaires qui ont le plus grossi. Il ne fait que prévenir : rien n’est supprimé ni mis en pause.',
        'de-DE': 'Warnung bei wenig Speicherplatz: Wenn auf dem Laufwerk mit dem Arbeitsbereich eines Bereichs oder Ihrem Temp-Ordner der freie Platz unter einen Schwellenwert fällt (standardmäßig 10 GB, einstellbar oder abschaltbar unter Einstellungen → Allgemein → Ressourcengrenzen), meldet Navide das im Hauptfenster und in den Chats des Haupt-Bots und nennt die Temp-Ordner, die am stärksten gewachsen sind. Es warnt nur: Nichts wird gelöscht oder angehalten.',
        'pt-BR': 'Alerta de pouco espaço em disco: quando o disco com o espaço de trabalho de um pane ou sua pasta temporária fica abaixo de um limite de espaço livre (10 GB por padrão, ajustável ou desativável em Configurações → Geral → Limites de recursos), o Navide avisa na janela principal e nos chats do bot principal, com as pastas temporárias que mais cresceram. Ele só avisa: nada é apagado nem pausado.',
        'ru-RU': 'Предупреждение о нехватке места: когда на диске с рабочим пространством панели или вашей временной папкой свободного места становится меньше порога (по умолчанию 10 ГБ; меняется или отключается в «Настройки → Общие → Ограничения ресурсов»), Navide сообщает об этом в главном окне и в чатах главного бота и называет временные папки, которые выросли больше всего. Это только предупреждение: ничего не удаляется и не приостанавливается.',
        'vi-VN': 'Cảnh báo ổ đĩa sắp đầy: khi ổ đĩa chứa không gian làm việc của pane hoặc thư mục tạm của bạn còn trống dưới ngưỡng (mặc định 10 GB, chỉnh hoặc tắt trong Cài đặt → Chung → Giới hạn tài nguyên), Navide báo cho bạn trong cửa sổ chính và trong các cuộc chat của bot chính, kèm các thư mục tạm tăng nhiều nhất. Navide chỉ cảnh báo: không xóa hay tạm dừng gì cả.',
      },
      {
        'zh-TW': '排程可設結束日，固定上限也更少：重複的排程可以設定結束時間，時間一到就自動關閉並保留。排程、分格之間的訊息、聊天頻道、額度自動切換等會擋住日常工作的上限已經拿掉，或改成可以調整的設定，多數有「不限制」或「自動」可選。',
        'en-US': 'Schedules that end, and fewer fixed limits: a repeating schedule can be given an end time; when it passes, the schedule is turned off and kept. Limits that stopped ordinary work — on schedules, messages between panes, chat channels, automatic account switching and more — are gone or are now settings you can change, most with No limit or Auto.',
        'ja-JP': 'スケジュールに終了日、固定の上限も減少：繰り返しのスケジュールに終了日時を設定でき、過ぎるとスケジュールはオフになって残ります。スケジュール、ペイン間のメッセージ、チャットチャネル、アカウントの自動切り替えなどで日常の作業を止めていた上限はなくなるか、変更できる設定になり、多くは「上限なし」や「自動」を選べます。',
        'zh-CN': '计划任务可设结束日，固定上限也更少：重复的计划任务可以设置结束时间，时间一到就自动关闭并保留。计划任务、分格之间的消息、聊天频道、额度自动切换等会挡住日常工作的上限已经去掉，或改成可以调整的设置，多数有“不限制”或“自动”可选。',
        'ko-KR': '종료일이 있는 예약, 줄어든 고정 한도: 반복 예약에 종료 시각을 정할 수 있으며, 그 시각이 지나면 예약은 꺼진 채로 남습니다. 예약, pane 사이의 메시지, 채팅 채널, 계정 자동 전환 등에서 일상 작업을 막던 한도는 없어지거나 바꿀 수 있는 설정이 되었고, 대부분 제한 없음이나 자동을 고를 수 있습니다.',
        'es-ES': 'Programaciones con fin y menos límites fijos: una programación repetida puede tener una hora de fin; cuando pasa, se desactiva y se conserva. Los límites que frenaban el trabajo diario —en programaciones, mensajes entre panes, canales de chat, el cambio automático de cuenta y más— desaparecen o pasan a ser ajustes que puedes cambiar, la mayoría con Sin límite o Automático.',
        'fr-FR': 'Des planifications qui se terminent, et moins de limites fixes : une planification récurrente peut recevoir une heure de fin ; une fois passée, elle est désactivée et conservée. Les limites qui bloquaient le travail courant — sur les planifications, les messages entre panes, les canaux de discussion, le changement automatique de compte et plus encore — disparaissent ou deviennent des réglages modifiables, la plupart avec Sans limite ou Automatique.',
        'de-DE': 'Zeitpläne mit Ende und weniger feste Grenzen: Ein wiederkehrender Zeitplan kann eine Endzeit bekommen; danach wird er ausgeschaltet und bleibt erhalten. Grenzen, die normale Arbeit aufgehalten haben – bei Zeitplänen, Nachrichten zwischen Bereichen, Chat-Kanälen, dem automatischen Kontowechsel und mehr –, sind weggefallen oder jetzt Einstellungen, die Sie ändern können, meist mit Ohne Limit oder Automatisch.',
        'pt-BR': 'Agendamentos com fim e menos limites fixos: um agendamento repetido pode ter um horário de término; depois dele, o agendamento é desligado e mantido. Os limites que travavam o trabalho do dia a dia — em agendamentos, mensagens entre panes, canais de chat, troca automática de conta e mais — sumiram ou viraram configurações que você pode mudar, a maioria com Sem limite ou Automático.',
        'ru-RU': 'Расписания с окончанием и меньше жёстких лимитов: повторяющемуся расписанию можно задать время окончания; после него расписание выключается и сохраняется. Лимиты, мешавшие обычной работе, — для расписаний, сообщений между панелями, чат-каналов, автоматического переключения аккаунтов и не только — убраны или стали настройками, которые можно менять, чаще всего с вариантами «Без лимита» или «Авто».',
        'vi-VN': 'Lịch chạy có ngày kết thúc và ít giới hạn cố định hơn: lịch chạy lặp lại có thể đặt thời điểm kết thúc; quá thời điểm đó lịch sẽ tắt và được giữ lại. Các giới hạn từng chặn công việc thường ngày — với lịch chạy, tin nhắn giữa các pane, kênh chat, tự chuyển tài khoản và hơn thế — đã được bỏ hoặc thành cài đặt bạn có thể đổi, phần lớn có Không giới hạn hoặc Tự động.',
      },
      {
        'zh-TW': '首次啟動精靈改版：電腦上已經有的 CLI 排在最前面，其他的以卡片呈現，附「安裝」按鈕和搜尋框，進度條顯示目前在第幾步。安裝完成會顯示結果、花費時間和版本；失敗時會顯示最後幾行輸出，並提供「重試」「在終端機開啟」「複製錯誤」。',
        'en-US': 'A clearer first-run wizard: CLIs already on your computer are listed first, the others are tiles with an Install button and a search box, and a progress bar shows where you are. A finished install shows its result, time taken and version; a failed one shows its last lines with Retry, Open in Terminal and Copy error.',
        'ja-JP': '初回起動ウィザードを一新：すでにコンピュータにある CLI が先頭に並び、ほかの CLI は「インストール」ボタンと検索ボックス付きのタイルで表示され、進行状況バーで今どのステップかがわかります。インストールが終わると結果、所要時間、バージョンが表示され、失敗したときは最後の数行と「再試行」「ターミナルで開く」「エラーをコピー」が表示されます。',
        'zh-CN': '首次启动向导改版：电脑上已经有的 CLI 排在最前面，其他的以卡片呈现，带“安装”按钮和搜索框，进度条显示目前在第几步。安装完成会显示结果、耗时和版本；失败时会显示最后几行输出，并提供“重试”“在终端打开”“复制错误”。',
        'ko-KR': '더 알기 쉬워진 첫 실행 마법사: 컴퓨터에 이미 있는 CLI가 맨 앞에 나오고, 나머지는 설치 버튼과 검색창이 있는 타일로 보이며, 진행 막대로 지금 단계를 알 수 있습니다. 설치가 끝나면 결과, 걸린 시간, 버전이 표시되고, 실패하면 마지막 몇 줄과 함께 다시 시도, 터미널에서 열기, 오류 복사가 나타납니다.',
        'es-ES': 'Un asistente de primer inicio más claro: las CLI que ya tienes en el ordenador aparecen primero, las demás son fichas con un botón Instalar y un cuadro de búsqueda, y una barra de progreso muestra en qué paso estás. Una instalación terminada muestra el resultado, el tiempo y la versión; una fallida muestra sus últimas líneas con Reintentar, Abrir en Terminal y Copiar error.',
        'fr-FR': 'Un assistant de premier lancement plus clair : les CLI déjà présentes sur votre ordinateur s’affichent en premier, les autres sont des vignettes avec un bouton Installer et un champ de recherche, et une barre de progression indique où vous en êtes. Une installation terminée affiche son résultat, sa durée et sa version ; une installation échouée affiche ses dernières lignes avec Réessayer, Ouvrir dans Terminal et Copier l’erreur.',
        'de-DE': 'Ein übersichtlicherer Einrichtungsassistent: CLIs, die schon auf Ihrem Computer sind, stehen zuerst, die anderen sind Kacheln mit einer Schaltfläche Installieren und einem Suchfeld, und ein Fortschrittsbalken zeigt, wo Sie stehen. Eine abgeschlossene Installation zeigt Ergebnis, Dauer und Version; eine fehlgeschlagene zeigt ihre letzten Zeilen mit Erneut versuchen, Im Terminal öffnen und Fehler kopieren.',
        'pt-BR': 'Um assistente de primeira execução mais claro: as CLIs que já estão no seu computador aparecem primeiro, as outras são blocos com um botão Instalar e uma caixa de busca, e uma barra de progresso mostra em que etapa você está. Uma instalação concluída mostra o resultado, o tempo e a versão; uma que falhou mostra as últimas linhas com Tentar de novo, Abrir no Terminal e Copiar erro.',
        'ru-RU': 'Понятнее мастер первого запуска: CLI, которые уже есть на компьютере, идут первыми, остальные показаны плитками с кнопкой «Установить» и полем поиска, а индикатор показывает, на каком вы шаге. После установки видны результат, затраченное время и версия; при ошибке — последние строки вывода и кнопки «Повторить», «Открыть в „Терминале“» и «Скопировать ошибку».',
        'vi-VN': 'Trình hướng dẫn lần đầu rõ ràng hơn: các CLI đã có trên máy được xếp đầu tiên, các CLI khác là ô có nút Cài đặt và ô tìm kiếm, và thanh tiến trình cho biết bạn đang ở bước nào. Cài xong sẽ hiện kết quả, thời gian và phiên bản; cài lỗi sẽ hiện những dòng cuối kèm Thử lại, Mở trong Terminal và Sao chép lỗi.',
      },
      {
        'zh-TW': '修正：在很忙的 Windows 電腦上，關閉、開啟、還原分格和傳訊息給分格不再逾時或放棄；Linux 剛啟動時不再讓一個 CPU 核心一直滿載；自動回收不再收掉正在回合中、或背景還有工作在跑的分格；很矮的分格在 CLI 工作時也會持續更新；退出時還在工作的分格，重新啟動後會接著做。',
        'en-US': 'Fixes: on a busy Windows computer, closing, opening and restoring panes and sending them messages no longer time out or give up; right after launch on Linux, Navide no longer keeps a CPU core at 100%; automatic reclaim no longer reclaims a pane in the middle of a turn or while work is still running in its background; very short panes keep updating while their CLI works; and panes that were working when you quit carry on after the restart.',
        'ja-JP': '修正：混雑した Windows コンピュータで、ペインを閉じる・開く・復元する操作やペインへのメッセージ送信がタイムアウトしたり、あきらめたりしなくなりました。Linux で起動直後に CPU コアが 1 つ使い切られたままになることがなくなりました。自動回収は、ターンの途中のペインや、バックグラウンドでまだ作業が動いているペインを回収しなくなりました。とても低いペインでも CLI の作業中に表示が更新され続けます。終了時に作業中だったペインは、再起動後に続きから再開します。',
        'zh-CN': '修复：在很忙的 Windows 电脑上，关闭、打开、恢复分格和给分格发消息不再超时或放弃；Linux 刚启动时不再让一个 CPU 核心一直满载；自动回收不再收掉正在回合中、或后台还有工作在跑的分格；很矮的分格在 CLI 工作时也会持续更新；退出时还在工作的分格，重新启动后会接着做。',
        'ko-KR': '수정: 바쁜 Windows 컴퓨터에서 pane을 닫거나 열거나 복원하고 pane에 메시지를 보내는 작업이 더 이상 시간 초과되거나 중단되지 않습니다. Linux에서 실행 직후 CPU 코어 하나가 계속 100 %로 묶이지 않습니다. 자동 회수는 턴 도중이거나 백그라운드에서 아직 작업이 돌고 있는 pane을 회수하지 않습니다. 아주 낮은 pane도 CLI가 작업하는 동안 계속 갱신됩니다. 종료할 때 작업 중이던 pane은 다시 시작한 뒤 이어서 작업합니다.',
        'es-ES': 'Correcciones: en un ordenador Windows muy ocupado, cerrar, abrir y restaurar panes y enviarles mensajes ya no caduca ni se abandona; justo después de iniciar en Linux, Navide ya no mantiene un núcleo de la CPU al 100 %; la recuperación automática ya no recupera un pane a mitad de turno ni mientras sigue habiendo trabajo en segundo plano; los panes muy bajos siguen actualizándose mientras su CLI trabaja; y los panes que estaban trabajando al salir continúan tras reiniciar.',
        'fr-FR': 'Corrections : sur un ordinateur Windows très occupé, fermer, ouvrir et restaurer des panes et leur envoyer des messages n’expire plus et n’abandonne plus ; juste après le lancement sous Linux, Navide ne maintient plus un cœur du processeur à 100 % ; la récupération automatique ne récupère plus un pane en plein tour ni tant qu’un travail tourne encore en arrière-plan ; les panes très bas continuent de se mettre à jour pendant que leur CLI travaille ; et les panes qui travaillaient quand vous avez quitté reprennent après le redémarrage.',
        'de-DE': 'Korrekturen: Auf einem stark ausgelasteten Windows-Computer laufen Schließen, Öffnen und Wiederherstellen von Bereichen und das Senden von Nachrichten an sie nicht mehr in Zeitüberschreitungen und werden nicht mehr aufgegeben; direkt nach dem Start unter Linux hält Navide keinen CPU-Kern mehr bei 100 %; die automatische Rückgewinnung holt keinen Bereich mehr mitten in einem Zug zurück oder solange im Hintergrund noch Arbeit läuft; sehr niedrige Bereiche aktualisieren sich weiter, während ihre CLI arbeitet; und Bereiche, die beim Beenden noch arbeiteten, machen nach dem Neustart weiter.',
        'pt-BR': 'Correções: em um computador Windows muito ocupado, fechar, abrir e restaurar panes e enviar mensagens a eles não expira nem desiste mais; logo após iniciar no Linux, o Navide não mantém mais um núcleo da CPU em 100 %; a recuperação automática não recupera mais um pane no meio de um turno nem enquanto ainda há trabalho rodando em segundo plano; panes muito baixos continuam se atualizando enquanto a CLI trabalha; e panes que estavam trabalhando quando você saiu continuam depois de reiniciar.',
        'ru-RU': 'Исправления: на сильно загруженном компьютере с Windows закрытие, открытие и восстановление панелей и отправка им сообщений больше не завершаются по тайм-ауту и не прерываются; сразу после запуска в Linux Navide больше не держит одно ядро процессора на 100 %; автоматическое освобождение больше не забирает панель посреди хода или пока в её фоне ещё идёт работа; очень низкие панели продолжают обновляться, пока работает их CLI; а панели, работавшие в момент выхода, продолжают после перезапуска.',
        'vi-VN': 'Sửa lỗi: trên máy Windows đang rất bận, việc đóng, mở, khôi phục pane và gửi tin nhắn cho pane không còn hết thời gian chờ hay bỏ dở; ngay sau khi khởi động trên Linux, Navide không còn giữ một lõi CPU ở 100 %; tự động thu hồi không còn thu hồi pane đang giữa lượt hoặc khi vẫn còn việc chạy nền; pane rất thấp vẫn cập nhật khi CLI đang làm việc; và các pane đang làm việc lúc bạn thoát sẽ làm tiếp sau khi khởi động lại.',
      },
      {
        'zh-TW': '已知限制：在 Windows 上，每開關一個分格，Navide 會佔用少量系統記憶體（約 50 KB），要等 Navide 重新啟動才會釋放。',
        'en-US': 'Known limitations: on Windows, each pane you open and close leaves a small amount of system memory (about 50 KB) in use by Navide until Navide restarts.',
        'ja-JP': '既知の制限：Windows では、ペインを開いて閉じるたびに Navide が少量のシステムメモリ（約 50 KB）を使ったままになり、Navide を再起動するまで解放されません。',
        'zh-CN': '已知限制：在 Windows 上，每开关一个分格，Navide 会占用少量系统内存（约 50 KB），要等 Navide 重新启动才会释放。',
        'ko-KR': '알려진 제한: Windows에서는 pane을 열고 닫을 때마다 Navide가 약간의 시스템 메모리(약 50 KB)를 계속 사용하며, Navide를 다시 시작해야 해제됩니다.',
        'es-ES': 'Limitaciones conocidas: en Windows, cada pane que abres y cierras deja una pequeña cantidad de memoria del sistema (unos 50 KB) en uso por Navide hasta que Navide se reinicia.',
        'fr-FR': 'Limites connues : sous Windows, chaque pane ouvert puis fermé laisse une petite quantité de mémoire système (environ 50 Ko) utilisée par Navide jusqu’à son redémarrage.',
        'de-DE': 'Bekannte Einschränkungen: Unter Windows bleibt bei jedem Bereich, den Sie öffnen und schließen, ein wenig Systemspeicher (etwa 50 KB) von Navide belegt, bis Navide neu startet.',
        'pt-BR': 'Limitações conhecidas: no Windows, cada pane que você abre e fecha deixa uma pequena quantidade de memória do sistema (cerca de 50 KB) em uso pelo Navide até o Navide reiniciar.',
        'ru-RU': 'Известные ограничения: в Windows каждая открытая и закрытая панель оставляет немного системной памяти (около 50 КБ) занятой Navide до его перезапуска.',
        'vi-VN': 'Hạn chế đã biết: trên Windows, mỗi pane bạn mở rồi đóng để lại một ít bộ nhớ hệ thống (khoảng 50 KB) mà Navide vẫn giữ cho đến khi Navide khởi động lại.',
      },
    ],
  },
  {
    version: '0.2.53',
    videos: [
      { url: 'https://youtu.be/06HLqVEun98', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/seOZW4blJg0', kind: 'shorts' },
    ],
    title: {
      'zh-TW': '第三方外掛更強：Windows 沙盒、經 Navide 連網、聊天平台與 Git 帳號',
      'en-US': 'Stronger Third-Party Plugins: a Windows Sandbox, Network Through Navide, Chat Platforms and Git Accounts',
      'ja-JP': 'サードパーティ製プラグインを強化：Windows のサンドボックス、Navide 経由の通信、チャットプラットフォームと Git アカウント',
      'zh-CN': '第三方插件更强：Windows 沙箱、经 Navide 联网、聊天平台与 Git 账号',
      'ko-KR': '더 강해진 서드파티 플러그인: Windows 샌드박스, Navide를 통한 네트워크, 채팅 플랫폼과 Git 계정',
      'es-ES': 'Plugins de terceros más capaces: sandbox en Windows, red a través de Navide, plataformas de chat y cuentas de Git',
      'fr-FR': 'Des plugins tiers plus capables : sandbox sous Windows, réseau via Navide, plateformes de discussion et comptes Git',
      'de-DE': 'Stärkere Plugins von Drittanbietern: Sandbox unter Windows, Netzwerk über Navide, Chat-Plattformen und Git-Konten',
      'pt-BR': 'Plugins de terceiros mais capazes: sandbox no Windows, rede pelo Navide, plataformas de chat e contas do Git',
      'ru-RU': 'Сторонние плагины стали сильнее: песочница в Windows, сеть через Navide, чат-платформы и аккаунты Git',
      'vi-VN': 'Plugin bên thứ ba mạnh hơn: sandbox trên Windows, kết nối mạng qua Navide, nền tảng chat và tài khoản Git',
    },
    highlights: [
      {
        'zh-TW': 'Windows 也能用第三方外掛的後端：外掛現在在 Windows 上也能帶自己的後端和 agent 工具，和 macOS、Linux 一樣。每個後端都在自己的沙盒裡執行：只能讀寫自己的資料夾，碰不到你的檔案、Navide 的資料和其他外掛，本身也不能連網。需要連網的外掛要先列出網址，由 Navide 代為連線：只連那些網址，也只限你自己發起的操作；安裝卡會列出每一個網址。',
        'en-US': 'Third-party plugin backends on Windows: a plugin can now bring its own backend and agent tools on Windows too, as on macOS and Linux. Each backend runs in its own sandbox: it reads and writes only its own folder, cannot reach your files, Navide’s data or other plugins, and has no network of its own. A plugin that needs the internet lists its hosts, and Navide connects for it — only to those hosts, and only for actions you started; the install card names every host.',
        'ja-JP': 'Windows でもサードパーティ製プラグインのバックエンドが使えるように：macOS や Linux と同じく、Windows でもプラグインが独自のバックエンドとエージェントツールを持てるようになりました。各バックエンドは専用のサンドボックスで動き、読み書きできるのは自分のフォルダだけで、あなたのファイルや Navide のデータ、ほかのプラグインには触れられず、自分ではネットワークにも接続できません。インターネットが必要なプラグインは接続先を宣言し、Navide が代わりに接続します。接続先はその宣言したホストだけ、操作もあなたが始めたものだけで、インストールカードにすべてのホストが表示されます。',
        'zh-CN': 'Windows 也能用第三方插件的后端：插件现在在 Windows 上也能带自己的后端和 agent 工具，和 macOS、Linux 一样。每个后端都在自己的沙箱里运行：只能读写自己的文件夹，碰不到你的文件、Navide 的数据和其他插件，本身也不能联网。需要联网的插件要先列出网址，由 Navide 代为连接：只连那些网址，也只限你自己发起的操作；安装卡会列出每一个网址。',
        'ko-KR': 'Windows에서도 서드파티 플러그인 백엔드 사용: 이제 macOS, Linux처럼 Windows에서도 플러그인이 자체 백엔드와 에이전트 도구를 가질 수 있습니다. 각 백엔드는 자기만의 샌드박스에서 실행되어 자기 폴더만 읽고 쓸 수 있고, 사용자의 파일, Navide 데이터, 다른 플러그인에는 접근할 수 없으며 스스로는 네트워크에 연결하지 못합니다. 인터넷이 필요한 플러그인은 접속할 호스트를 선언하고 Navide가 대신 연결합니다. 선언한 호스트에만, 사용자가 시작한 작업에만 연결하며 설치 카드에 모든 호스트가 표시됩니다.',
        'es-ES': 'Backends de plugins de terceros en Windows: un plugin ya puede traer su propio backend y herramientas de agente también en Windows, como en macOS y Linux. Cada backend se ejecuta en su propio sandbox: solo lee y escribe en su propia carpeta, no puede llegar a tus archivos, a los datos de Navide ni a otros plugins, y no tiene red propia. Un plugin que necesita internet declara sus hosts y Navide se conecta por él: solo a esos hosts y solo para acciones que iniciaste tú; la tarjeta de instalación muestra cada host.',
        'fr-FR': 'Backends de plugins tiers sous Windows : un plugin peut désormais apporter son propre backend et ses outils d’agent sous Windows aussi, comme sous macOS et Linux. Chaque backend s’exécute dans sa propre sandbox : il ne lit et n’écrit que dans son propre dossier, n’atteint ni vos fichiers, ni les données de Navide, ni les autres plugins, et n’a pas de réseau à lui. Un plugin qui a besoin d’Internet déclare ses hôtes, et Navide se connecte pour lui — uniquement à ces hôtes, et uniquement pour des actions que vous avez lancées ; la carte d’installation nomme chaque hôte.',
        'de-DE': 'Backends von Drittanbieter-Plugins unter Windows: Ein Plugin kann jetzt auch unter Windows ein eigenes Backend und eigene Agent-Werkzeuge mitbringen, wie unter macOS und Linux. Jedes Backend läuft in seiner eigenen Sandbox: Es liest und schreibt nur in seinem eigenen Ordner, erreicht weder Ihre Dateien noch die Daten von Navide oder andere Plugins und hat kein eigenes Netzwerk. Ein Plugin, das das Internet braucht, nennt seine Hosts, und Navide verbindet sich für es – nur mit diesen Hosts und nur für Aktionen, die Sie gestartet haben; die Installationskarte nennt jeden Host.',
        'pt-BR': 'Backends de plugins de terceiros no Windows: um plugin agora pode trazer o próprio backend e ferramentas de agente também no Windows, como no macOS e no Linux. Cada backend roda na própria sandbox: só lê e grava na própria pasta, não alcança seus arquivos, os dados do Navide nem outros plugins, e não tem rede própria. Um plugin que precisa de internet declara seus hosts e o Navide se conecta por ele — só a esses hosts e só para ações que você iniciou; o cartão de instalação mostra cada host.',
        'ru-RU': 'Бэкенды сторонних плагинов в Windows: теперь плагин и в Windows может принести свой бэкенд и инструменты для агентов, как в macOS и Linux. Каждый бэкенд работает в своей песочнице: читает и пишет только в своей папке, не видит ваших файлов, данных Navide и других плагинов и сам не выходит в сеть. Плагин, которому нужен интернет, перечисляет свои хосты, и Navide подключается за него — только к этим хостам и только для действий, которые начали вы; карточка установки показывает каждый хост.',
        'vi-VN': 'Backend của plugin bên thứ ba trên Windows: giờ plugin cũng có thể mang backend và công cụ agent riêng trên Windows, giống macOS và Linux. Mỗi backend chạy trong sandbox riêng: chỉ đọc ghi thư mục của chính nó, không chạm được tệp của bạn, dữ liệu của Navide hay plugin khác, và tự nó không có mạng. Plugin cần internet phải khai báo các host, và Navide kết nối thay nó — chỉ tới các host đó và chỉ cho thao tác do bạn khởi động; thẻ cài đặt liệt kê từng host.',
      },
      {
        'zh-TW': '外掛能做更多事，每一步由你決定：外掛可以在「設定 → Channels」加入新的聊天平台（bot token 只會送到它宣告的網址），用 Navide 保存的 Git 帳號推送和拉取而看不到 token，用你的 Navide Cloud 帳號發佈 plan，為自己的指令建議快捷鍵，也能把任務交給 agent 分格。這些步驟 Navide 都會先問你。',
        'en-US': 'More a plugin can do, with you deciding each step: a plugin can add a chat platform to Settings → Channels (its bot token goes only to the hosts it declared), push and pull with the Git accounts saved in Navide without ever seeing a token, publish a plan with your Navide Cloud account, suggest shortcuts for its own commands, and hand a task to an agent pane. Navide asks you first for each of these.',
        'ja-JP': 'プラグインにできることが増え、各ステップはあなたが決めます：プラグインは「設定 → Channels」に新しいチャットプラットフォームを追加でき（bot トークンは宣言したホストにだけ送られます）、Navide に保存された Git アカウントでトークンを見ずに push と pull ができ、あなたの Navide Cloud アカウントで plan を公開し、自分のコマンドにショートカットを提案し、エージェントのペインにタスクを渡せます。いずれも Navide が先にあなたに確認します。',
        'zh-CN': '插件能做更多事，每一步由你决定：插件可以在“设置 → Channels”加入新的聊天平台（bot token 只会发到它声明的网址），用 Navide 保存的 Git 账号推送和拉取而看不到 token，用你的 Navide Cloud 账号发布 plan，为自己的指令建议快捷键，也能把任务交给 agent 分格。这些步骤 Navide 都会先问你。',
        'ko-KR': '플러그인이 할 수 있는 일이 늘었고, 각 단계는 사용자가 정합니다: 플러그인은 설정 → Channels에 새 채팅 플랫폼을 추가하고(bot 토큰은 선언한 호스트로만 전송), Navide에 저장된 Git 계정으로 토큰을 보지 않고 push·pull하고, 사용자의 Navide Cloud 계정으로 plan을 게시하고, 자기 명령의 단축키를 제안하고, 에이전트 pane에 작업을 넘길 수 있습니다. 이 모든 단계에서 Navide가 먼저 묻습니다.',
        'es-ES': 'Un plugin puede hacer más, y tú decides cada paso: puede añadir una plataforma de chat en Ajustes → Channels (su token de bot solo va a los hosts que declaró), hacer push y pull con las cuentas de Git guardadas en Navide sin ver nunca un token, publicar un plan con tu cuenta de Navide Cloud, sugerir atajos para sus propios comandos y pasar una tarea a un pane de agente. Navide te pregunta antes en cada caso.',
        'fr-FR': 'Un plugin peut faire davantage, et vous décidez de chaque étape : il peut ajouter une plateforme de discussion dans Réglages → Channels (son jeton de bot ne part que vers les hôtes déclarés), faire des push et des pull avec les comptes Git enregistrés dans Navide sans jamais voir de jeton, publier un plan avec votre compte Navide Cloud, proposer des raccourcis pour ses propres commandes et confier une tâche à un pane d’agent. Navide vous demande d’abord à chaque fois.',
        'de-DE': 'Mehr, was ein Plugin kann – jeden Schritt entscheiden Sie: Ein Plugin kann unter Einstellungen → Channels eine Chat-Plattform hinzufügen (sein Bot-Token geht nur an die angegebenen Hosts), mit den in Navide gespeicherten Git-Konten pushen und pullen, ohne je ein Token zu sehen, einen Plan mit Ihrem Navide-Cloud-Konto veröffentlichen, Tastenkürzel für seine eigenen Befehle vorschlagen und eine Aufgabe an einen Agent-Bereich übergeben. Navide fragt Sie bei jedem dieser Schritte zuerst.',
        'pt-BR': 'Um plugin pode fazer mais, e você decide cada passo: ele pode adicionar uma plataforma de chat em Configurações → Channels (o token do bot só vai para os hosts declarados), fazer push e pull com as contas do Git salvas no Navide sem nunca ver um token, publicar um plan com sua conta do Navide Cloud, sugerir atalhos para os próprios comandos e passar uma tarefa para um pane de agente. O Navide pergunta antes em cada caso.',
        'ru-RU': 'Плагин может больше, а каждый шаг решаете вы: он может добавить чат-платформу в «Настройки → Channels» (токен бота уходит только на объявленные хосты), делать push и pull через аккаунты Git, сохранённые в Navide, ни разу не видя токена, публиковать plan через ваш аккаунт Navide Cloud, предлагать сочетания клавиш для своих команд и передавать задачу панели агента. На каждом из этих шагов Navide сначала спрашивает вас.',
        'vi-VN': 'Plugin làm được nhiều hơn, và bạn quyết định từng bước: plugin có thể thêm nền tảng chat vào Cài đặt → Channels (token bot chỉ gửi tới các host đã khai báo), push và pull bằng tài khoản Git lưu trong Navide mà không bao giờ thấy token, đăng plan bằng tài khoản Navide Cloud của bạn, đề xuất phím tắt cho lệnh của chính nó và giao việc cho một pane agent. Navide hỏi bạn trước ở mỗi bước này.',
      },
      {
        'zh-TW': '給外掛開發者：navide-plugin dev <資料夾> 會把資料夾交給執行中的 Navide，由你在視窗裡檢視、核准後才載入。manifest 現在可以自己決定側欄分頁和標題列按鈕的位置，也能附上給 agent 的說明；支援的 CLI 不用重開分格就能看到新外掛的工具。Plans 或 Mini-IDE 起不來時，會出現附「重試」「修復」「重新安裝」的面板。',
        'en-US': 'For plugin developers: navide-plugin dev <folder> hands a folder to the running Navide, which loads it only after you review and approve it in the window. A manifest can now place its own sidebar tab and title-bar button and carry notes for agents, and CLIs that support it see a new plugin’s tools without restarting the pane. When Plans or the Mini-IDE cannot start, a panel offers Retry, Repair and Reinstall.',
        'ja-JP': 'プラグイン開発者向け：navide-plugin dev <フォルダ> でフォルダを起動中の Navide に渡せます。読み込まれるのは、あなたがウィンドウで確認して承認した後だけです。manifest でサイドバーのタブとタイトルバーのボタンの位置を指定でき、エージェント向けのメモも添えられます。対応する CLI ではペインを再起動しなくても新しいプラグインのツールが見えます。Plans や Mini-IDE が起動できないときは、「再試行」「修復」「再インストール」付きのパネルが表示されます。',
        'zh-CN': '给插件开发者：navide-plugin dev <文件夹> 会把文件夹交给运行中的 Navide，由你在窗口里查看、批准后才加载。manifest 现在可以自己决定侧栏标签页和标题栏按钮的位置，也能附上给 agent 的说明；支持的 CLI 不用重开分格就能看到新插件的工具。Plans 或 Mini-IDE 启动不了时，会出现带“重试”“修复”“重新安装”的面板。',
        'ko-KR': '플러그인 개발자용: navide-plugin dev <폴더>로 폴더를 실행 중인 Navide에 넘기면, 사용자가 창에서 검토하고 승인한 뒤에만 로드됩니다. 이제 manifest에서 사이드바 탭과 제목 표시줄 버튼의 위치를 정하고 에이전트용 메모를 붙일 수 있으며, 지원하는 CLI는 pane을 다시 시작하지 않아도 새 플러그인의 도구를 봅니다. Plans나 Mini-IDE를 시작할 수 없을 때는 다시 시도, 복구, 다시 설치가 있는 패널이 나타납니다.',
        'es-ES': 'Para quien desarrolla plugins: navide-plugin dev <carpeta> pasa una carpeta al Navide en ejecución, que la carga solo después de que la revises y apruebes en la ventana. Un manifest ya puede colocar su propia pestaña lateral y su botón en la barra de título, y llevar notas para los agentes; las CLI que lo admiten ven las herramientas de un plugin nuevo sin reiniciar el pane. Cuando Plans o el Mini-IDE no pueden iniciarse, un panel ofrece Reintentar, Reparar y Reinstalar.',
        'fr-FR': 'Pour les développeurs de plugins : navide-plugin dev <dossier> confie un dossier au Navide en cours d’exécution, qui ne le charge qu’après votre examen et votre accord dans la fenêtre. Un manifest peut désormais placer son propre onglet latéral et son bouton de barre de titre, et porter des notes pour les agents ; les CLI qui le prennent en charge voient les outils d’un nouveau plugin sans redémarrer le pane. Quand Plans ou le Mini-IDE ne peut pas démarrer, un panneau propose Réessayer, Réparer et Réinstaller.',
        'de-DE': 'Für Plugin-Entwickler: navide-plugin dev <Ordner> übergibt einen Ordner an das laufende Navide, das ihn erst lädt, nachdem Sie ihn im Fenster geprüft und genehmigt haben. Ein Manifest kann jetzt seinen eigenen Seitenleisten-Tab und seine Titelleisten-Schaltfläche platzieren und Hinweise für Agenten mitbringen; CLIs, die das unterstützen, sehen die Werkzeuge eines neuen Plugins, ohne den Bereich neu zu starten. Wenn Plans oder die Mini-IDE nicht starten können, bietet ein Panel Erneut versuchen, Reparieren und Neu installieren an.',
        'pt-BR': 'Para quem desenvolve plugins: navide-plugin dev <pasta> entrega uma pasta ao Navide em execução, que só a carrega depois que você revisa e aprova na janela. Um manifest agora pode posicionar a própria aba lateral e o botão na barra de título, e levar notas para os agentes; as CLIs que dão suporte veem as ferramentas de um plugin novo sem reiniciar o pane. Quando o Plans ou o Mini-IDE não consegue iniciar, um painel oferece Tentar de novo, Reparar e Reinstalar.',
        'ru-RU': 'Для разработчиков плагинов: navide-plugin dev <папка> передаёт папку запущенному Navide, и тот загружает её, только когда вы проверите и одобрите её в окне. Manifest теперь сам задаёт место своей вкладки на боковой панели и кнопки в заголовке окна и может содержать заметки для агентов; CLI, которые это поддерживают, видят инструменты нового плагина без перезапуска панели. Если Plans или Mini-IDE не запускается, появляется панель с кнопками «Повторить», «Восстановить» и «Переустановить».',
        'vi-VN': 'Dành cho nhà phát triển plugin: navide-plugin dev <thư mục> giao một thư mục cho Navide đang chạy, và Navide chỉ nạp nó sau khi bạn xem và chấp thuận trong cửa sổ. Manifest giờ có thể tự đặt thẻ thanh bên và nút trên thanh tiêu đề, kèm ghi chú cho agent; các CLI hỗ trợ sẽ thấy công cụ của plugin mới mà không cần khởi động lại pane. Khi Plans hoặc Mini-IDE không khởi động được, một bảng hiện ra với Thử lại, Sửa và Cài lại.',
      },
      {
        'zh-TW': '修正：使用中的 Claude 帳號額度用完時，會重新自動切換帳號，並請被中斷的分格接著做；拖曳排序後的分格在重新載入後維持順序，也只會在同一個工作區內移動；含清單或表格的 Telegram 訊息不再遺失；分格變窄時，標頭把按鈕收進「…」選單，名稱不再被擠掉；狀態列把燈號分組，視窗變窄時自動收合；Windows 上一段時間沒有輸出的 CLI 安裝會提示仍在執行。',
        'en-US': 'Fixes: when the active Claude account runs out, Navide switches accounts again and tells the pane it stopped to carry on; dragged panes keep their order after a reload and move only within one workspace; Telegram messages with lists or tables are no longer lost; a narrow pane’s header folds its controls into a … menu instead of squeezing the name; the status bar groups its lights and shrinks with the window; and a Windows CLI install that prints nothing for a while says it is still running.',
        'ja-JP': '修正：使用中の Claude アカウントの上限に達したとき、再び自動でアカウントを切り替え、中断されたペインに続きを頼むようになりました。ドラッグで並べ替えたペインは再読み込み後も順序を保ち、同じワークスペースの中だけで動きます。リストや表を含む Telegram メッセージが失われなくなりました。幅の狭いペインではヘッダーのボタンが「…」メニューにまとまり、名前が押しつぶされません。ステータスバーはランプをグループにまとめ、ウィンドウが狭いと自動で縮みます。Windows でしばらく出力のない CLI のインストールは、まだ実行中であることを表示します。',
        'zh-CN': '修复：正在使用的 Claude 账号额度用完时，会重新自动切换账号，并请被中断的分格接着做；拖动排序后的分格在重新加载后保持顺序，也只会在同一个工作区内移动；含列表或表格的 Telegram 消息不再丢失；分格变窄时，标题栏把按钮收进“…”菜单，名称不再被挤掉；状态栏把指示灯分组，窗口变窄时自动收起；Windows 上一段时间没有输出的 CLI 安装会提示仍在运行。',
        'ko-KR': '수정: 사용 중인 Claude 계정의 한도가 다 되면 다시 자동으로 계정을 전환하고, 중단된 pane에 이어서 하라고 알립니다. 드래그로 정렬한 pane은 다시 불러온 뒤에도 순서를 유지하고 같은 워크스페이스 안에서만 움직입니다. 목록이나 표가 있는 Telegram 메시지가 더 이상 사라지지 않습니다. 좁은 pane의 머리글은 이름을 짓누르지 않고 컨트롤을 … 메뉴에 접어 넣습니다. 상태 표시줄은 표시등을 묶고 창이 좁아지면 줄어듭니다. Windows에서 한동안 출력이 없는 CLI 설치는 아직 실행 중이라고 알려 줍니다.',
        'es-ES': 'Correcciones: cuando la cuenta de Claude activa se queda sin cuota, Navide vuelve a cambiar de cuenta y le pide al pane detenido que continúe; los panes arrastrados conservan su orden tras recargar y solo se mueven dentro de un espacio de trabajo; los mensajes de Telegram con listas o tablas ya no se pierden; la cabecera de un pane estrecho recoge sus controles en un menú … en lugar de aplastar el nombre; la barra de estado agrupa sus indicadores y se encoge con la ventana; y una instalación de CLI en Windows que no muestra nada durante un rato avisa de que sigue en marcha.',
        'fr-FR': 'Corrections : quand le compte Claude actif est épuisé, Navide change à nouveau de compte et demande au pane interrompu de continuer ; les panes déplacés gardent leur ordre après un rechargement et ne bougent qu’au sein d’un même espace de travail ; les messages Telegram avec des listes ou des tableaux ne se perdent plus ; l’en-tête d’un pane étroit range ses commandes dans un menu … au lieu d’écraser le nom ; la barre d’état regroupe ses voyants et se réduit avec la fenêtre ; et une installation de CLI sous Windows qui n’affiche rien pendant un moment indique qu’elle est toujours en cours.',
        'de-DE': 'Korrekturen: Wenn das aktive Claude-Konto aufgebraucht ist, wechselt Navide wieder das Konto und sagt dem angehaltenen Bereich, dass er weitermachen soll; verschobene Bereiche behalten ihre Reihenfolge nach dem Neuladen und bewegen sich nur innerhalb eines Arbeitsbereichs; Telegram-Nachrichten mit Listen oder Tabellen gehen nicht mehr verloren; der Kopf eines schmalen Bereichs klappt seine Bedienelemente in ein …-Menü, statt den Namen zu quetschen; die Statusleiste gruppiert ihre Anzeigen und schrumpft mit dem Fenster; und eine CLI-Installation unter Windows, die eine Weile nichts ausgibt, meldet, dass sie noch läuft.',
        'pt-BR': 'Correções: quando a conta do Claude ativa esgota a cota, o Navide volta a trocar de conta e pede ao pane interrompido que continue; panes arrastados mantêm a ordem depois de recarregar e só se movem dentro de um espaço de trabalho; mensagens do Telegram com listas ou tabelas não se perdem mais; o cabeçalho de um pane estreito recolhe os controles em um menu … em vez de espremer o nome; a barra de status agrupa os indicadores e encolhe com a janela; e uma instalação de CLI no Windows que fica um tempo sem mostrar nada avisa que ainda está em andamento.',
        'ru-RU': 'Исправления: когда у активного аккаунта Claude заканчивается лимит, Navide снова переключает аккаунт и просит остановленную панель продолжить; перетащенные панели сохраняют порядок после перезагрузки и перемещаются только внутри одного рабочего пространства; сообщения Telegram со списками или таблицами больше не теряются; заголовок узкой панели убирает элементы управления в меню «…», а не сжимает имя; строка состояния группирует индикаторы и сжимается вместе с окном; установка CLI в Windows, которая долго ничего не выводит, сообщает, что ещё идёт.',
        'vi-VN': 'Sửa lỗi: khi tài khoản Claude đang dùng hết hạn mức, Navide lại tự chuyển tài khoản và nhắc pane bị dừng làm tiếp; pane đã kéo sắp xếp giữ thứ tự sau khi tải lại và chỉ di chuyển trong cùng một không gian làm việc; tin nhắn Telegram có danh sách hoặc bảng không còn bị mất; đầu pane hẹp gom các nút vào menu … thay vì ép tên; thanh trạng thái nhóm các đèn và thu gọn theo cửa sổ; và một lần cài CLI trên Windows lâu không có đầu ra sẽ báo vẫn đang chạy.',
      },
      {
        'zh-TW': '已知限制：在 Windows Server 2025 上，沙盒中的外掛後端無法啟動「丟棄輸入或輸出」的子程序（Windows 10、11 不受影響）；外掛提供的聊天平台只支援文字，也還不支援 LINE 這類 webhook 平台；主程式內建的 Plans 備援再保留一版。',
        'en-US': 'Known limitations: on Windows Server 2025 a sandboxed plugin backend cannot start a child process with its input or output discarded (Windows 10 and 11 are not affected); chat platforms from plugins carry text only, and webhook platforms such as LINE are not supported yet; the App’s built-in Plans fallback stays for one more release.',
        'ja-JP': '既知の制限：Windows Server 2025 では、サンドボックス内のプラグインのバックエンドが、入力や出力を捨てる設定の子プロセスを起動できません（Windows 10、11 は影響なし）。プラグインが提供するチャットプラットフォームはテキストのみで、LINE のような webhook 型のプラットフォームにはまだ対応していません。アプリ内蔵の Plans の予備機能はもう 1 リリース残ります。',
        'zh-CN': '已知限制：在 Windows Server 2025 上，沙箱中的插件后端无法启动“丢弃输入或输出”的子进程（Windows 10、11 不受影响）；插件提供的聊天平台只支持文字，也还不支持 LINE 这类 webhook 平台；主程序内置的 Plans 备用功能再保留一个版本。',
        'ko-KR': '알려진 제한: Windows Server 2025에서는 샌드박스 안의 플러그인 백엔드가 입력이나 출력을 버리도록 한 하위 프로세스를 시작할 수 없습니다(Windows 10, 11은 영향 없음). 플러그인이 제공하는 채팅 플랫폼은 텍스트만 지원하며 LINE 같은 webhook 플랫폼은 아직 지원하지 않습니다. 앱에 내장된 Plans 대체 기능은 한 릴리스 더 유지됩니다.',
        'es-ES': 'Limitaciones conocidas: en Windows Server 2025, el backend de un plugin en el sandbox no puede iniciar un proceso hijo con su entrada o salida descartada (Windows 10 y 11 no se ven afectados); las plataformas de chat de los plugins solo admiten texto y aún no hay plataformas por webhook como LINE; el respaldo de Plans integrado en la app se mantiene una versión más.',
        'fr-FR': 'Limites connues : sous Windows Server 2025, le backend d’un plugin dans sa sandbox ne peut pas lancer un processus enfant dont l’entrée ou la sortie est ignorée (Windows 10 et 11 ne sont pas concernés) ; les plateformes de discussion fournies par les plugins ne gèrent que le texte, et les plateformes par webhook comme LINE ne sont pas encore prises en charge ; la solution de secours de Plans intégrée à l’app reste encore une version.',
        'de-DE': 'Bekannte Einschränkungen: Unter Windows Server 2025 kann das Backend eines Plugins in der Sandbox keinen Kindprozess starten, dessen Ein- oder Ausgabe verworfen wird (Windows 10 und 11 sind nicht betroffen); Chat-Plattformen aus Plugins unterstützen nur Text, und Webhook-Plattformen wie LINE werden noch nicht unterstützt; der in die App eingebaute Ersatz für Plans bleibt noch eine Version erhalten.',
        'pt-BR': 'Limitações conhecidas: no Windows Server 2025, o backend de um plugin na sandbox não consegue iniciar um processo filho com a entrada ou a saída descartada (Windows 10 e 11 não são afetados); as plataformas de chat dos plugins só aceitam texto, e plataformas por webhook como o LINE ainda não são suportadas; o recurso de reserva do Plans embutido no app continua por mais uma versão.',
        'ru-RU': 'Известные ограничения: в Windows Server 2025 бэкенд плагина в песочнице не может запустить дочерний процесс с отброшенным вводом или выводом (Windows 10 и 11 это не затрагивает); чат-платформы из плагинов передают только текст, а webhook-платформы вроде LINE пока не поддерживаются; встроенная в приложение резервная версия Plans остаётся ещё на один выпуск.',
        'vi-VN': 'Hạn chế đã biết: trên Windows Server 2025, backend của plugin trong sandbox không khởi động được tiến trình con có đầu vào hoặc đầu ra bị bỏ đi (Windows 10 và 11 không bị ảnh hưởng); nền tảng chat từ plugin chỉ hỗ trợ văn bản, và chưa hỗ trợ nền tảng webhook như LINE; phương án dự phòng Plans có sẵn trong ứng dụng được giữ thêm một bản phát hành.',
      },
    ],
  },
  {
    version: '0.2.52',
    videos: [
      { url: 'https://youtu.be/iukQyHU0--Q', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/89NK5lNmkj0', kind: 'shorts' },
    ],
    title: {
      'zh-TW': '分格協作：群組對話、一題多答，Plans 完全獨立成外掛',
      'en-US': 'Panes Working Together: Group Chats, Ask Several, and Plans as Its Own Plugin',
      'ja-JP': 'ペインの協働：グループチャット、複数に質問、Plans は完全に独立したプラグインに',
      'zh-CN': '分格协作：群组频道、一题多答，Plans 完全独立成插件',
      'ko-KR': 'pane 협업: 그룹 채팅, 여러 곳에 질문, 완전히 독립한 Plans 플러그인',
      'es-ES': 'Panes que trabajan juntos: chats de grupo, Preguntar a varios y Plans como plugin propio',
      'fr-FR': 'Des panes qui travaillent ensemble : discussions de groupe, Demander à plusieurs et Plans devient un plugin à part',
      'de-DE': 'Bereiche arbeiten zusammen: Gruppenchats, Mehrere fragen und Plans als eigenes Plugin',
      'pt-BR': 'Panes trabalhando juntos: chats em grupo, Perguntar a vários e Plans como plugin próprio',
      'ru-RU': 'Панели работают вместе: групповые чаты, «Спросить нескольких» и Plans как отдельный плагин',
      'vi-VN': 'Các pane cùng làm việc: trò chuyện nhóm, Hỏi nhiều nơi và Plans thành plugin riêng',
    },
    highlights: [
      {
        'zh-TW': '群組對話：多個分格可以在同一個頻道像團隊一樣交流。從「指揮」分頁下方新的「群組頻道」建立，預設第一位成員當指揮。每個分格只收到頻道規則、共用摘要和它還沒看過的訊息（最多 1,500 tokens），沒話說的回 PASS，10 分鐘沒有新內容就自動安靜，用量條顯示每小時預算。需要做決定時，指揮可以插入主持段：訂主題和發言順序、一次一人，最後產出結論卡，可以存成 plan。指揮分格關掉時，進行中的主持段會暫停並保留。',
        'en-US': 'Group chats: several panes can talk in one chat like a team. Create one from the new Group chats section in the Commanders tab; by default the first member is its commander. Each pane gets only the chat’s rules, a shared summary and the messages it has not seen (at most 1,500 tokens), a pane with nothing new answers PASS, the chat goes quiet after 10 minutes with nothing new, and a usage bar shows the hourly budget. When a decision is needed, the commander can open a moderated segment — a topic and a speaking order, one member at a time — that ends in a conclusion card you can save as a plan. If the commander’s pane closes, a running segment is paused and kept.',
        'ja-JP': 'グループチャット：複数のペインが一つのチャットでチームのように話し合えます。「コマンダー」タブの下にある新しい「グループチャット」から作成でき、既定では最初のメンバーがコマンダーになります。各ペインに届くのはチャットのルール、共有の要約、まだ見ていないメッセージだけ（最大 1,500 トークン）で、言うことがなければ PASS と答え、10 分間新しい内容がなければ自動で静かになります。使用量バーには 1 時間あたりの予算が表示されます。決めることがあるときは、コマンダーが司会セグメントを挟めます。テーマと発言順を決めて一人ずつ話し、最後に結論カードができ、plan として保存できます。コマンダーのペインが閉じると、進行中のセグメントは一時停止して残ります。',
        'zh-CN': '群组频道：多个分格可以在同一个频道像团队一样交流。从“指挥”标签页下方新的“群组频道”创建，默认第一位成员担任指挥。每个分格只收到频道规则、共享摘要和它还没看过的消息（最多 1,500 tokens），没话说的回 PASS，10 分钟没有新内容就自动安静，用量条显示每小时预算。需要做决定时，指挥可以插入主持段：定主题和发言顺序、一次一人，最后生成结论卡，可以存为 plan。指挥分格关闭时，进行中的主持段会暂停并保留。',
        'ko-KR': '그룹 채팅: 여러 pane이 한 채팅에서 팀처럼 대화할 수 있습니다. 커맨더 탭 아래의 새 그룹 채팅에서 만들 수 있고, 기본으로 첫 번째 멤버가 커맨더가 됩니다. 각 pane은 채팅 규칙, 공유 요약, 아직 보지 않은 메시지만 받으며(최대 1,500토큰), 새로 할 말이 없으면 PASS로 답하고, 10분 동안 새 내용이 없으면 자동으로 조용해집니다. 사용량 막대가 시간당 예산을 보여 줍니다. 결정이 필요할 때 커맨더는 사회 구간을 열 수 있습니다. 주제와 발언 순서를 정해 한 명씩 말하고, 끝에 plan으로 저장할 수 있는 결론 카드가 나옵니다. 커맨더 pane이 닫히면 진행 중인 구간은 일시 정지되고 유지됩니다.',
        'es-ES': 'Chats de grupo: varios panes pueden hablar en un mismo chat como un equipo. Créalo desde la nueva sección Chats de grupo de la pestaña Comandantes; por defecto, el primer miembro es su comandante. Cada pane recibe solo las reglas del chat, un resumen compartido y los mensajes que aún no ha visto (como máximo 1.500 tokens); un pane sin nada nuevo responde PASS, el chat se queda en silencio tras 10 minutos sin novedades y una barra de uso muestra el presupuesto por hora. Cuando hay que decidir algo, el comandante puede abrir un segmento moderado —un tema y un orden de turnos, un miembro cada vez— que termina en una tarjeta de conclusión que puedes guardar como plan. Si el pane del comandante se cierra, el segmento en curso se pausa y se conserva.',
        'fr-FR': 'Discussions de groupe : plusieurs panes peuvent échanger dans une même discussion, comme une équipe. Créez-en une depuis la nouvelle section Discussions de groupe de l’onglet Commandants ; par défaut, le premier membre en est le commandant. Chaque pane ne reçoit que les règles de la discussion, un résumé partagé et les messages qu’il n’a pas encore vus (1 500 jetons au plus) ; un pane qui n’a rien de nouveau répond PASS, la discussion se tait après 10 minutes sans nouveauté et une barre d’utilisation affiche le budget horaire. Quand une décision s’impose, le commandant peut ouvrir un segment modéré — un sujet et un ordre de parole, un membre à la fois — qui se termine par une carte de conclusion à enregistrer comme plan. Si le pane du commandant se ferme, le segment en cours est mis en pause et conservé.',
        'de-DE': 'Gruppenchats: Mehrere Bereiche können in einem Chat wie ein Team miteinander reden. Angelegt wird er im neuen Abschnitt Gruppenchats unter dem Tab Kommandanten; standardmäßig ist das erste Mitglied sein Kommandant. Jeder Bereich bekommt nur die Regeln des Chats, eine gemeinsame Zusammenfassung und die Nachrichten, die er noch nicht gesehen hat (höchstens 1.500 Tokens); ein Bereich ohne Neues antwortet PASS, der Chat wird nach 10 Minuten ohne Neues still, und eine Verbrauchsleiste zeigt das Stundenbudget. Steht eine Entscheidung an, kann der Kommandant einen moderierten Abschnitt öffnen – ein Thema und eine Rednerfolge, ein Mitglied nach dem anderen –, der mit einer Ergebniskarte endet, die sich als Plan speichern lässt. Schließt sich der Bereich des Kommandanten, wird ein laufender Abschnitt pausiert und bleibt erhalten.',
        'pt-BR': 'Chats em grupo: vários panes podem conversar em um mesmo chat como uma equipe. Crie um pela nova seção Chats em grupo na aba Comandantes; por padrão, o primeiro membro é o comandante. Cada pane recebe só as regras do chat, um resumo compartilhado e as mensagens que ainda não viu (no máximo 1.500 tokens); um pane sem nada novo responde PASS, o chat fica em silêncio depois de 10 minutos sem novidades e uma barra de uso mostra o orçamento por hora. Quando é preciso decidir algo, o comandante pode abrir um segmento moderado — um tema e uma ordem de fala, um membro por vez — que termina em um cartão de conclusão que você pode salvar como plan. Se o pane do comandante fechar, o segmento em andamento é pausado e mantido.',
        'ru-RU': 'Групповые чаты: несколько панелей могут общаться в одном чате, как команда. Чат создаётся в новом разделе «Групповые чаты» на вкладке «Командиры»; по умолчанию его командир — первый участник. Каждая панель получает только правила чата, общее резюме и ещё не прочитанные сообщения (не более 1500 токенов); панель, которой нечего добавить, отвечает PASS, через 10 минут без нового чат затихает, а полоса расхода показывает часовой бюджет. Когда нужно принять решение, командир может открыть модерируемый отрезок — тема и порядок выступлений, по одному участнику, — который заканчивается карточкой с выводом; её можно сохранить как plan. Если панель командира закрывается, идущий отрезок приостанавливается и сохраняется.',
        'vi-VN': 'Trò chuyện nhóm: nhiều pane có thể trao đổi trong cùng một cuộc trò chuyện như một đội. Tạo từ mục Trò chuyện nhóm mới trong thẻ Chỉ huy; mặc định thành viên đầu tiên là chỉ huy. Mỗi pane chỉ nhận quy tắc của nhóm, bản tóm tắt chung và các tin nhắn nó chưa xem (tối đa 1.500 token); pane không có gì mới sẽ trả lời PASS, nhóm tự im lặng sau 10 phút không có nội dung mới, và thanh sử dụng hiển thị ngân sách mỗi giờ. Khi cần quyết định, chỉ huy có thể mở một đoạn điều phối — chủ đề và thứ tự phát biểu, mỗi lần một thành viên — kết thúc bằng thẻ kết luận có thể lưu thành plan. Nếu pane của chỉ huy đóng, đoạn đang chạy sẽ tạm dừng và được giữ lại.',
      },
      {
        'zh-TW': '一題多答：一個問題同時問 2～4 個分格（不同 CLI、模型或帳號），答案陸續並排顯示，附 token 和耗時。預設開啟，入口有分格標頭的「問多個」、＋選單、右鍵選單和 ⌥⌘M。送出前會看到預估花費，以及哪些帳號快沒額度；收到後可以逐行比較兩份答案、投票、請評審分格評選，或請一個分格合併，再把選中的答案送回發問的分格、交給新分格接續或存進 plan。借用的分格不會被打斷或關閉，收尾只釋放這次自己開的分格。agent 也能用 cli_multi_ask 做同樣的事。',
        'en-US': 'Ask several: send one question to 2–4 panes at once — different CLIs, models or accounts — and see the answers side by side as they arrive, with tokens and time. It is on by default; open it from the pane header’s Ask several button, the + menu, the right-click menu or ⌥⌘M. Before sending you see an estimate and which accounts are close to their quota; afterwards you can compare two answers line by line, vote, ask a judge pane or have one pane merge them, and send the one you pick back to the pane that asked, on to a new pane or into a plan. Panes you borrow are never interrupted or closed, and clean-up releases only the panes the run opened. Agents can do the same with cli_multi_ask.',
        'ja-JP': '複数に質問：一つの質問を 2～4 個のペイン（CLI、モデル、アカウントが異なっても可）に同時に送り、届いた順に回答を並べて、トークン数と所要時間とともに表示します。既定でオンで、ペインのヘッダーの「複数に質問」、＋メニュー、右クリックメニュー、⌥⌘M から開けます。送信前に見積もりと残りクォータの少ないアカウントがわかり、回答後は 2 つの回答を行ごとに比較したり、投票したり、審査役のペインに選ばせたり、一つのペインにまとめさせたりできます。選んだ回答は質問元のペインへ戻す、新しいペインで続ける、plan に保存する、のいずれかに送れます。借りたペインが中断されたり閉じられたりすることはなく、後片付けではこの実行で開いたペインだけを解放します。エージェントも cli_multi_ask で同じことができます。',
        'zh-CN': '一题多答：一个问题同时问 2～4 个分格（不同 CLI、模型或账号），答案陆续并排显示，附 token 和耗时。默认开启，入口有分格标题栏的“问多个”、＋菜单、右键菜单和 ⌥⌘M。发送前会看到预估花费，以及哪些账号额度快用完；收到后可以逐行比较两份答案、投票、请评审分格评选，或请一个分格合并，再把选中的答案送回提问的分格、交给新分格接续或存进 plan。借用的分格不会被打断或关闭，收尾只释放这次自己开的分格。agent 也能用 cli_multi_ask 做同样的事。',
        'ko-KR': '여러 곳에 질문: 질문 하나를 2~4개의 pane(서로 다른 CLI, 모델, 계정)에 동시에 보내고, 도착하는 대로 답을 나란히 토큰 수와 소요 시간과 함께 보여 줍니다. 기본으로 켜져 있으며 pane 머리글의 여러 곳에 질문 버튼, + 메뉴, 오른쪽 클릭 메뉴, ⌥⌘M으로 엽니다. 보내기 전에 예상 비용과 할당량이 거의 찬 계정을 보여 주고, 받은 뒤에는 두 답을 줄 단위로 비교하거나 투표하거나 심사 pane에게 고르게 하거나 한 pane에게 합치게 할 수 있습니다. 고른 답은 질문한 pane으로 돌려보내거나 새 pane에서 이어 가거나 plan에 저장할 수 있습니다. 빌린 pane은 중단되거나 닫히지 않으며, 정리할 때는 이번 실행이 연 pane만 해제합니다. 에이전트도 cli_multi_ask로 같은 일을 할 수 있습니다.',
        'es-ES': 'Preguntar a varios: envía una pregunta a 2–4 panes a la vez —con distintas CLI, modelos o cuentas— y ve las respuestas lado a lado a medida que llegan, con tokens y tiempo. Viene activado; ábrelo desde el botón Preguntar a varios de la cabecera del pane, el menú +, el menú contextual o ⌥⌘M. Antes de enviar ves una estimación y qué cuentas están cerca de su cuota; después puedes comparar dos respuestas línea a línea, votar, pedir a un pane juez que elija o a un pane que las fusione, y enviar la elegida de vuelta al pane que preguntó, a un pane nuevo o a un plan. Los panes prestados nunca se interrumpen ni se cierran, y la limpieza solo libera los panes que abrió la ejecución. Los agentes pueden hacer lo mismo con cli_multi_ask.',
        'fr-FR': 'Demander à plusieurs : envoyez une question à 2 à 4 panes à la fois — CLI, modèles ou comptes différents — et voyez les réponses côte à côte à mesure qu’elles arrivent, avec les jetons et la durée. Activé par défaut, il s’ouvre depuis le bouton Demander à plusieurs de l’en-tête du pane, le menu +, le menu contextuel ou ⌥⌘M. Avant l’envoi, vous voyez une estimation et les comptes proches de leur quota ; ensuite, vous pouvez comparer deux réponses ligne par ligne, voter, demander à un pane juge de choisir ou à un pane de les fusionner, puis renvoyer celle que vous retenez au pane qui a posé la question, à un nouveau pane ou dans un plan. Les panes empruntés ne sont jamais interrompus ni fermés, et le nettoyage ne libère que les panes ouverts par cette exécution. Les agents peuvent faire de même avec cli_multi_ask.',
        'de-DE': 'Mehrere fragen: Eine Frage geht gleichzeitig an 2–4 Bereiche – mit verschiedenen CLIs, Modellen oder Konten –, und die Antworten erscheinen nebeneinander, sobald sie eintreffen, mit Tokens und Dauer. Die Funktion ist standardmäßig an und öffnet sich über die Schaltfläche Mehrere fragen im Bereichskopf, das +-Menü, das Kontextmenü oder ⌥⌘M. Vor dem Senden sehen Sie eine Schätzung und welche Konten fast an ihrem Kontingent sind; danach können Sie zwei Antworten zeilenweise vergleichen, abstimmen, einen Bereich als Juror wählen lassen oder einen Bereich die Antworten zusammenführen lassen, und die gewählte Antwort an den fragenden Bereich zurückschicken, in einem neuen Bereich weiterführen oder in einem Plan speichern. Geliehene Bereiche werden nie unterbrochen oder geschlossen, und beim Aufräumen werden nur die Bereiche freigegeben, die der Lauf geöffnet hat. Agenten können dasselbe mit cli_multi_ask tun.',
        'pt-BR': 'Perguntar a vários: envie uma pergunta para 2–4 panes de uma vez — com CLIs, modelos ou contas diferentes — e veja as respostas lado a lado conforme chegam, com tokens e tempo. Vem ativado; abra pelo botão Perguntar a vários no cabeçalho do pane, pelo menu +, pelo menu de clique direito ou com ⌥⌘M. Antes de enviar, você vê uma estimativa e quais contas estão perto da cota; depois, pode comparar duas respostas linha a linha, votar, pedir a um pane juiz que escolha ou a um pane que as junte, e mandar a escolhida de volta ao pane que perguntou, para um pane novo ou para um plan. Panes emprestados nunca são interrompidos nem fechados, e a limpeza libera só os panes que a execução abriu. Agentes podem fazer o mesmo com cli_multi_ask.',
        'ru-RU': '«Спросить нескольких»: один вопрос сразу уходит в 2–4 панели — с разными CLI, моделями или аккаунтами, — и ответы по мере поступления показываются рядом, с токенами и временем. Функция включена по умолчанию и открывается кнопкой «Спросить нескольких» в заголовке панели, из меню +, контекстного меню или по ⌥⌘M. Перед отправкой видны оценка расходов и аккаунты, у которых заканчивается квота; потом можно сравнить два ответа построчно, проголосовать, поручить выбор панели-судье или объединение одной панели, а выбранный ответ отправить обратно в спросившую панель, в новую панель или в plan. Одолженные панели никогда не прерываются и не закрываются, а при уборке освобождаются только панели, открытые этим запуском. Агенты могут делать то же через cli_multi_ask.',
        'vi-VN': 'Hỏi nhiều nơi: gửi một câu hỏi tới 2–4 pane cùng lúc — khác CLI, mô hình hoặc tài khoản — và xem các câu trả lời cạnh nhau khi chúng về, kèm token và thời gian. Tính năng bật sẵn; mở bằng nút Hỏi nhiều nơi trên đầu pane, menu +, menu chuột phải hoặc ⌥⌘M. Trước khi gửi, bạn thấy ước tính và tài khoản nào sắp hết hạn mức; sau đó có thể so sánh hai câu trả lời theo từng dòng, bình chọn, nhờ một pane giám khảo chọn hoặc một pane gộp lại, rồi gửi câu đã chọn về pane đã hỏi, sang pane mới hoặc vào plan. Pane được mượn không bao giờ bị ngắt hay đóng, và khi dọn dẹp chỉ giải phóng các pane do lượt này mở. Agent cũng làm được điều tương tự với cli_multi_ask.',
      },
      {
        'zh-TW': 'Plans 完全獨立成外掛：Plans 外掛自己宣告它的方法和 plan_* 工具，更新不必再等 Navide 發版；agent 使用的工具名稱不變。agent 也能把圖表當成資料放進 plan（plan_set_block、plan_remove_block、plan_check_blocks），報告以 PDF 傳到 Telegram 時，第一張圖會另外以圖片送出。',
        'en-US': 'Plans as its own plugin: the Plans plugin now declares its own methods and plan_* tools, so it can be updated without a new Navide release; the tool names agents use are unchanged. Agents can also put charts into a plan as data (plan_set_block, plan_remove_block, plan_check_blocks), and a report sent to Telegram as a PDF brings its first figure along as an image.',
        'ja-JP': 'Plans が完全に独立したプラグインに：Plans プラグインが自分のメソッドと plan_* ツールを宣言するようになり、Navide のリリースを待たずに更新できます。エージェントが使うツール名は変わりません。エージェントは図表をデータとして plan に入れることもでき（plan_set_block、plan_remove_block、plan_check_blocks）、PDF で Telegram に送るレポートには最初の図が画像として添えられます。',
        'zh-CN': 'Plans 完全独立成插件：Plans 插件自己声明它的方法和 plan_* 工具，更新不必再等 Navide 发版；agent 使用的工具名称不变。agent 也能把图表作为数据放进 plan（plan_set_block、plan_remove_block、plan_check_blocks），报告以 PDF 发到 Telegram 时，第一张图会另外以图片发送。',
        'ko-KR': '완전히 독립한 Plans 플러그인: Plans 플러그인이 자기 메서드와 plan_* 도구를 직접 선언하므로 Navide 릴리스를 기다리지 않고 업데이트할 수 있습니다. 에이전트가 쓰는 도구 이름은 그대로입니다. 에이전트는 차트를 데이터로 plan에 넣을 수도 있고(plan_set_block, plan_remove_block, plan_check_blocks), PDF로 Telegram에 보내는 보고서에는 첫 번째 그림이 이미지로 함께 갑니다.',
        'es-ES': 'Plans como plugin propio: el plugin Plans declara ahora sus propios métodos y herramientas plan_*, así que puede actualizarse sin esperar una versión de Navide; los nombres de herramienta que usan los agentes no cambian. Los agentes también pueden poner gráficos en un plan como datos (plan_set_block, plan_remove_block, plan_check_blocks), y un informe enviado a Telegram como PDF incluye su primera figura como imagen.',
        'fr-FR': 'Plans devient un plugin à part : le plugin Plans déclare désormais lui-même ses méthodes et ses outils plan_*, et peut donc être mis à jour sans attendre une version de Navide ; les noms d’outils utilisés par les agents ne changent pas. Les agents peuvent aussi placer des graphiques dans un plan sous forme de données (plan_set_block, plan_remove_block, plan_check_blocks), et un rapport envoyé sur Telegram en PDF est accompagné de sa première figure en image.',
        'de-DE': 'Plans als eigenes Plugin: Das Plans-Plugin deklariert seine Methoden und plan_*-Werkzeuge jetzt selbst und lässt sich daher ohne neue Navide-Version aktualisieren; die Werkzeugnamen, die Agenten nutzen, bleiben gleich. Agenten können außerdem Diagramme als Daten in einen Plan legen (plan_set_block, plan_remove_block, plan_check_blocks), und ein Bericht, der als PDF an Telegram geht, bringt seine erste Abbildung als Bild mit.',
        'pt-BR': 'Plans como plugin próprio: o plugin Plans agora declara os próprios métodos e ferramentas plan_*, então pode ser atualizado sem esperar uma versão do Navide; os nomes de ferramenta que os agentes usam não mudam. Os agentes também podem colocar gráficos em um plan como dados (plan_set_block, plan_remove_block, plan_check_blocks), e um relatório enviado ao Telegram em PDF leva a primeira figura junto como imagem.',
        'ru-RU': 'Plans как отдельный плагин: плагин Plans теперь сам объявляет свои методы и инструменты plan_*, поэтому его можно обновлять, не дожидаясь выпуска Navide; имена инструментов для агентов не изменились. Агенты также могут добавлять в plan диаграммы в виде данных (plan_set_block, plan_remove_block, plan_check_blocks), а отчёт, отправленный в Telegram в виде PDF, сопровождается первой иллюстрацией в виде изображения.',
        'vi-VN': 'Plans thành plugin riêng: plugin Plans giờ tự khai báo phương thức và công cụ plan_* của mình, nên có thể cập nhật mà không cần chờ Navide phát hành; tên công cụ mà agent dùng không đổi. Agent cũng có thể đưa biểu đồ vào plan dưới dạng dữ liệu (plan_set_block, plan_remove_block, plan_check_blocks), và báo cáo gửi lên Telegram dạng PDF sẽ kèm hình đầu tiên dưới dạng ảnh.',
      },
      {
        'zh-TW': 'Windows 啟動變快：安裝或更新後第一次啟動，不必再等 Defender 一個一個檢查後端檔案約 30 秒，安裝程式會先在背景檢查好；設定精靈載入時約 5 秒的卡頓也修掉了。安裝 CLI 時，每張卡片下方各有自己的安裝終端。另外，所有平台的「卡住子程序」提示不再誤報：Navide 自己的訊息喚醒 hook 本來就會閒置等待，之前卻被當成卡住，分格每 20 分鐘被叫醒一次、白白消耗額度；現在不再列入提示，同一個程序也只提醒一次。',
        'en-US': 'A faster start on Windows: the first start after an install or update no longer waits about 30 seconds while Defender checks the backend’s files one by one — the installer has them checked in the background beforehand — and the 5-second stall while the setup wizard loaded is gone. Each CLI you install now shows its install terminal right under its own card. On every platform, the stuck-process notice no longer misfires: Navide’s own message-wake hook, which waits idle by design, was reported as stuck, so idle panes were woken every 20 minutes and spent quota; it is no longer reported, and each process is reported only once.',
        'ja-JP': 'Windows での起動が速く：インストールや更新の後の初回起動で、Defender がバックエンドのファイルを一つずつ検査する約 30 秒を待たなくてよくなりました。インストーラーが事前にバックグラウンドで検査を済ませます。セットアップウィザードの読み込み中に起きていた約 5 秒の固まりも解消しました。CLI をインストールすると、それぞれのカードのすぐ下にインストール用ターミナルが表示されます。また、すべてのプラットフォームで「停止した子プロセス」の通知が誤報しなくなりました。Navide 自身のメッセージ起床用フックは設計上アイドルで待機しますが、停止と判定され、待機中のペインが 20 分ごとに起こされてクォータを消費していました。今後は通知の対象にならず、同じプロセスの通知も一度だけです。',
        'zh-CN': 'Windows 启动变快：安装或更新后第一次启动，不必再等 Defender 一个一个检查后端文件约 30 秒，安装程序会先在后台检查好；设置向导加载时约 5 秒的卡顿也修好了。安装 CLI 时，每张卡片下方各有自己的安装终端。另外，所有平台的“卡住子进程”提示不再误报：Navide 自己的消息唤醒 hook 本来就会闲置等待，之前却被当成卡住，分格每 20 分钟被叫醒一次、白白消耗额度；现在不再列入提示，同一个进程也只提醒一次。',
        'ko-KR': '더 빨라진 Windows 시작: 설치나 업데이트 후 첫 실행에서 Defender가 백엔드 파일을 하나씩 검사하는 약 30초를 더 이상 기다리지 않습니다. 설치 프로그램이 미리 백그라운드에서 검사를 마쳐 둡니다. 설정 마법사를 불러올 때 생기던 약 5초 멈춤도 고쳤습니다. CLI를 설치하면 각 카드 바로 아래에 설치 터미널이 따로 표시됩니다. 또한 모든 플랫폼에서 멈춘 하위 프로세스 알림이 더 이상 잘못 뜨지 않습니다. Navide 자체의 메시지 깨우기 hook은 원래 유휴 상태로 기다리는데 멈춘 것으로 보고되어, 대기 중인 pane이 20분마다 깨어나 할당량을 썼습니다. 이제 이 hook은 보고하지 않으며 같은 프로세스는 한 번만 알립니다.',
        'es-ES': 'Inicio más rápido en Windows: el primer inicio tras instalar o actualizar ya no espera unos 30 segundos mientras Defender revisa uno a uno los archivos del backend —el instalador los deja revisados en segundo plano de antemano— y desaparece el bloqueo de 5 segundos al cargar el asistente de configuración. Cada CLI que instalas muestra ahora su terminal de instalación justo debajo de su propia tarjeta. En todas las plataformas, el aviso de proceso atascado ya no salta por error: el hook de activación por mensajes del propio Navide, que espera inactivo por diseño, se notificaba como atascado, así que los panes inactivos se despertaban cada 20 minutos y gastaban cuota; ya no se notifica y cada proceso se avisa una sola vez.',
        'fr-FR': 'Un démarrage plus rapide sous Windows : le premier démarrage après une installation ou une mise à jour n’attend plus une trentaine de secondes pendant que Defender vérifie un à un les fichiers du backend — l’installateur les fait vérifier en arrière-plan au préalable — et le blocage de 5 secondes au chargement de l’assistant de configuration a disparu. Chaque CLI installée affiche désormais son terminal d’installation juste sous sa propre carte. Sur toutes les plateformes, l’avis de processus bloqué ne se déclenche plus à tort : le hook de réveil par message de Navide, qui attend inactif par conception, était signalé comme bloqué, si bien que les panes inactifs étaient réveillés toutes les 20 minutes et consommaient du quota ; il n’est plus signalé, et chaque processus n’est signalé qu’une fois.',
        'de-DE': 'Schnellerer Start unter Windows: Der erste Start nach einer Installation oder einem Update wartet nicht mehr etwa 30 Sekunden, während Defender die Dateien des Backends nacheinander prüft – der Installer lässt sie vorher im Hintergrund prüfen –, und das 5-Sekunden-Stocken beim Laden des Einrichtungsassistenten ist behoben. Jede CLI, die Sie installieren, zeigt ihr Installationsterminal jetzt direkt unter ihrer eigenen Karte. Auf allen Plattformen schlägt der Hinweis auf hängende Prozesse nicht mehr fälschlich an: Navides eigener Hook zum Aufwecken per Nachricht, der bewusst untätig wartet, wurde als hängend gemeldet, sodass untätige Bereiche alle 20 Minuten geweckt wurden und Kontingent verbrauchten; er wird nicht mehr gemeldet, und jeder Prozess wird nur einmal gemeldet.',
        'pt-BR': 'Início mais rápido no Windows: a primeira abertura depois de instalar ou atualizar não espera mais cerca de 30 segundos enquanto o Defender verifica os arquivos do backend um a um — o instalador já deixa tudo verificado em segundo plano — e o travamento de 5 segundos ao carregar o assistente de configuração acabou. Cada CLI instalada agora mostra o próprio terminal de instalação logo abaixo do seu cartão. Em todas as plataformas, o aviso de processo travado não dispara mais por engano: o hook de despertar por mensagem do próprio Navide, que espera ocioso por projeto, era informado como travado, e os panes ociosos eram acordados a cada 20 minutos e gastavam cota; ele não é mais informado, e cada processo é avisado só uma vez.',
        'ru-RU': 'Быстрый запуск в Windows: первый запуск после установки или обновления больше не ждёт около 30 секунд, пока Defender по одному проверяет файлы бэкенда, — установщик заранее проверяет их в фоне, — а 5-секундное подвисание при загрузке мастера настройки исправлено. У каждого устанавливаемого CLI теперь свой терминал установки прямо под его карточкой. На всех платформах уведомление о зависшем процессе больше не срабатывает ложно: собственный хук Navide для пробуждения по сообщениям, который по замыслу простаивает в ожидании, считался зависшим, и простаивающие панели будились каждые 20 минут, расходуя квоту; теперь он не попадает в уведомления, а о каждом процессе сообщается только один раз.',
        'vi-VN': 'Khởi động nhanh hơn trên Windows: lần khởi động đầu sau khi cài đặt hoặc cập nhật không còn phải chờ khoảng 30 giây để Defender kiểm tra từng tệp của backend — trình cài đặt đã cho kiểm tra trước ở chế độ nền — và tình trạng đứng 5 giây khi trình hướng dẫn thiết lập tải đã được sửa. Mỗi CLI bạn cài giờ có terminal cài đặt riêng ngay dưới thẻ của nó. Trên mọi nền tảng, cảnh báo tiến trình bị treo không còn báo nhầm: hook đánh thức bằng tin nhắn của chính Navide vốn chờ ở trạng thái rảnh nhưng bị coi là treo, khiến pane đang rảnh bị đánh thức mỗi 20 phút và tốn hạn mức; giờ nó không còn bị báo, và mỗi tiến trình chỉ được báo một lần.',
      },
      {
        'zh-TW': '連結與語言：美化檢視裡的檔案路徑可以像終端的 ⌘-點擊一樣打開，程式碼裡的網址也能點，網址遇到全形標點會正確斷開，MSG 協定行各自分行。長對話切換到美化檢視也變快了：只先讀最新一頁，更早的內容往上捲時再載入。指揮介面補齊 11 種語言。',
        'en-US': 'Links and languages: in the formatted view, file paths open like a ⌘-click in the terminal, URLs inside code are clickable and end before full-width punctuation, and the MSG protocol lines stay on their own lines. Switching a long conversation to the formatted view is faster too: only the newest page is read first, and earlier turns load as you scroll up. The commander UI is now in all 11 languages.',
        'ja-JP': 'リンクと言語：整形表示でファイルパスをターミナルの ⌘ クリックと同じように開けるようになり、コード内の URL もクリックでき、URL は全角の句読点の手前で正しく区切られます。MSG プロトコルの行はそれぞれ独立した行で表示されます。長い会話を整形表示に切り替えるのも速くなりました。最初に読むのは最新のページだけで、それより前の内容は上にスクロールしたときに読み込みます。コマンダーの UI は 11 言語すべてに対応しました。',
        'zh-CN': '链接与语言：美化视图里的文件路径可以像终端的 ⌘-点击一样打开，代码里的网址也能点，网址遇到全角标点会正确断开，MSG 协议行各自分行。长对话切换到美化视图也变快了：只先读最新一页，更早的内容往上滚动时再加载。指挥界面补齐 11 种语言。',
        'ko-KR': '링크와 언어: 서식 보기에서 파일 경로를 터미널의 ⌘-클릭처럼 열 수 있고, 코드 안의 URL도 클릭할 수 있으며, URL은 전각 문장 부호 앞에서 올바르게 끊깁니다. MSG 프로토콜 줄은 각각 따로 표시됩니다. 긴 대화를 서식 보기로 전환하는 것도 빨라졌습니다. 먼저 최신 페이지만 읽고, 이전 내용은 위로 스크롤할 때 불러옵니다. 커맨더 UI가 11개 언어를 모두 지원합니다.',
        'es-ES': 'Enlaces e idiomas: en la vista formateada, las rutas de archivo se abren como con ⌘-clic en la terminal, las URL dentro del código se pueden pulsar y terminan antes de la puntuación de ancho completo, y las líneas del protocolo MSG quedan en líneas propias. Cambiar una conversación larga a la vista formateada también es más rápido: primero solo se lee la página más reciente, y lo anterior se carga al desplazarte hacia arriba. La interfaz de comandantes ya está en los 11 idiomas.',
        'fr-FR': 'Liens et langues : dans la vue mise en forme, les chemins de fichiers s’ouvrent comme avec ⌘-clic dans le terminal, les URL dans le code sont cliquables et s’arrêtent avant la ponctuation pleine chasse, et les lignes du protocole MSG restent sur des lignes à part. Passer une longue conversation à la vue mise en forme est aussi plus rapide : seule la page la plus récente est lue d’abord, et les échanges plus anciens se chargent quand vous remontez. L’interface des commandants est désormais disponible dans les 11 langues.',
        'de-DE': 'Links und Sprachen: In der formatierten Ansicht öffnen sich Dateipfade wie mit ⌘-Klick im Terminal, URLs in Code sind anklickbar und enden vor vollbreiten Satzzeichen, und die Zeilen des MSG-Protokolls stehen auf eigenen Zeilen. Auch das Umschalten eines langen Gesprächs in die formatierte Ansicht geht schneller: Zuerst wird nur die neueste Seite gelesen, Früheres lädt beim Hochscrollen. Die Kommandanten-Oberfläche gibt es jetzt in allen 11 Sprachen.',
        'pt-BR': 'Links e idiomas: na visualização formatada, caminhos de arquivo abrem como um ⌘-clique no terminal, URLs dentro de código são clicáveis e terminam antes da pontuação de largura total, e as linhas do protocolo MSG ficam em linhas próprias. Mudar uma conversa longa para a visualização formatada também ficou mais rápido: primeiro só a página mais recente é lida, e o que veio antes carrega quando você rola para cima. A interface de comandantes agora está nos 11 idiomas.',
        'ru-RU': 'Ссылки и языки: в оформленном виде пути к файлам открываются так же, как ⌘-щелчком в терминале, ссылки внутри кода кликабельны и заканчиваются перед полноширинной пунктуацией, а строки протокола MSG стоят на отдельных строках. Переключение длинного разговора в оформленный вид тоже стало быстрее: сначала читается только самая новая страница, а более ранние загружаются при прокрутке вверх. Интерфейс командиров теперь доступен на всех 11 языках.',
        'vi-VN': 'Liên kết và ngôn ngữ: trong chế độ định dạng, đường dẫn tệp mở như ⌘-nhấp trong terminal, URL trong mã có thể nhấp và dừng trước dấu câu toàn độ rộng, còn các dòng giao thức MSG nằm trên dòng riêng. Chuyển một cuộc trò chuyện dài sang chế độ định dạng cũng nhanh hơn: trước tiên chỉ đọc trang mới nhất, phần cũ hơn được tải khi bạn cuộn lên. Giao diện chỉ huy nay có đủ 11 ngôn ngữ.',
      },
      {
        'zh-TW': '已知限制：Windows 上 Navide 本身的執行檔第一次啟動仍要約 6 秒的 Defender 檢查，要靠程式碼簽章才能解決。主程式內建的 Plans 備援再保留一版，0.2.53 移除。群組對話的結論「存成 plan」需要桌面版的 Plans 外掛。Windows 安裝 CLI 時的亂碼沒能重現，這一版還沒有修正。一題多答需要 CLI 會回報回合結束，否則 15 分鐘後逾時。',
        'en-US': 'Known limitations: on Windows, Navide’s own executables still take about 6 seconds of Defender’s check on the first start, which only code signing can remove. The App’s built-in Plans fallback stays for one more release and is removed in 0.2.53. Saving a group chat’s conclusion as a plan needs the Plans plugin in the desktop app. Garbled text in the Windows CLI install terminal could not be reproduced, so it is not fixed in this release. Ask several needs a CLI that reports the end of its turn; otherwise the answer times out after 15 minutes.',
        'ja-JP': '既知の制限：Windows では、Navide 本体の実行ファイルが初回起動時に約 6 秒の Defender 検査を受けます。これはコード署名でしか解消できません。本体に組み込まれた Plans の予備機能はもう 1 リリース残し、0.2.53 で削除します。グループチャットの結論を plan として保存するには、デスクトップ版の Plans プラグインが必要です。Windows で CLI をインストールするときの文字化けは再現できなかったため、このリリースでは修正していません。複数に質問には、ターンの終了を通知できる CLI が必要です。そうでない場合は 15 分でタイムアウトします。',
        'zh-CN': '已知限制：Windows 上 Navide 本身的可执行文件第一次启动仍要约 6 秒的 Defender 检查，要靠代码签名才能解决。主程序内置的 Plans 备援再保留一版，0.2.53 移除。群组频道的结论“存为 plan”需要桌面版的 Plans 插件。Windows 安装 CLI 时的乱码没能重现，这一版还没有修正。一题多答需要 CLI 会回报回合结束，否则 15 分钟后超时。',
        'ko-KR': '알려진 제한: Windows에서 Navide 자체 실행 파일은 첫 실행 때 여전히 약 6초의 Defender 검사를 거치며, 이는 코드 서명으로만 없앨 수 있습니다. 앱에 내장된 Plans 대체 기능은 한 릴리스 더 유지하고 0.2.53에서 제거합니다. 그룹 채팅의 결론을 plan으로 저장하려면 데스크톱 앱의 Plans 플러그인이 필요합니다. Windows에서 CLI를 설치할 때 글자가 깨지는 문제는 재현하지 못해 이번 릴리스에서는 고치지 않았습니다. 여러 곳에 질문은 턴 종료를 알려 주는 CLI가 필요하며, 그렇지 않으면 15분 후 시간 초과됩니다.',
        'es-ES': 'Limitaciones conocidas: en Windows, los ejecutables propios de Navide siguen pasando unos 6 segundos por la revisión de Defender en el primer inicio, algo que solo la firma de código puede eliminar. La alternativa integrada de Plans en la app se mantiene una versión más y se elimina en 0.2.53. Guardar la conclusión de un chat de grupo como plan requiere el plugin Plans en la app de escritorio. El texto ilegible en la terminal de instalación de CLI en Windows no se pudo reproducir, así que no se corrige en esta versión. Preguntar a varios necesita una CLI que informe del final de su turno; si no, la respuesta caduca a los 15 minutos.',
        'fr-FR': 'Limites connues : sous Windows, les exécutables de Navide subissent encore environ 6 secondes de vérification par Defender au premier démarrage, ce que seule la signature du code peut supprimer. La solution de secours de Plans intégrée à l’application est conservée une version de plus et sera retirée en 0.2.53. Enregistrer la conclusion d’une discussion de groupe comme plan nécessite le plugin Plans dans l’application de bureau. Le texte illisible dans le terminal d’installation des CLI sous Windows n’a pas pu être reproduit ; il n’est donc pas corrigé dans cette version. Demander à plusieurs nécessite une CLI qui signale la fin de son tour ; sinon, la réponse expire au bout de 15 minutes.',
        'de-DE': 'Bekannte Einschränkungen: Unter Windows durchlaufen Navides eigene Programmdateien beim ersten Start weiterhin etwa 6 Sekunden Defender-Prüfung; das lässt sich nur mit Codesignierung beheben. Der eingebaute Plans-Ersatz der App bleibt noch eine Version erhalten und entfällt in 0.2.53. Das Speichern des Ergebnisses eines Gruppenchats als Plan braucht das Plans-Plugin in der Desktop-App. Unleserlicher Text im CLI-Installationsterminal unter Windows ließ sich nicht nachstellen und ist in dieser Version daher nicht behoben. Mehrere fragen braucht eine CLI, die das Ende ihres Zuges meldet; sonst läuft die Antwort nach 15 Minuten ab.',
        'pt-BR': 'Limitações conhecidas: no Windows, os executáveis do próprio Navide ainda passam por cerca de 6 segundos de verificação do Defender na primeira abertura, o que só a assinatura de código resolve. O recurso de reserva do Plans embutido no app fica por mais uma versão e sai na 0.2.53. Salvar a conclusão de um chat em grupo como plan exige o plugin Plans no app de desktop. O texto ilegível no terminal de instalação de CLIs no Windows não pôde ser reproduzido, por isso não foi corrigido nesta versão. Perguntar a vários precisa de uma CLI que informe o fim do turno; caso contrário, a resposta expira após 15 minutos.',
        'ru-RU': 'Известные ограничения: в Windows собственные исполняемые файлы Navide при первом запуске всё ещё проходят примерно 6-секундную проверку Defender; устранить её может только подпись кода. Встроенная в приложение резервная реализация Plans остаётся ещё на один выпуск и будет удалена в 0.2.53. Чтобы сохранить вывод группового чата как plan, нужен плагин Plans в настольном приложении. Искажённый текст в терминале установки CLI в Windows воспроизвести не удалось, поэтому в этом выпуске он не исправлен. Для «Спросить нескольких» нужен CLI, который сообщает о завершении хода; иначе ответ отменяется по тайм-ауту через 15 минут.',
        'vi-VN': 'Hạn chế đã biết: trên Windows, các tệp chạy của chính Navide vẫn mất khoảng 6 giây để Defender kiểm tra ở lần khởi động đầu, điều chỉ có ký mã mới khắc phục được. Phương án dự phòng Plans tích hợp trong ứng dụng được giữ thêm một bản và sẽ bị gỡ ở 0.2.53. Lưu kết luận của trò chuyện nhóm thành plan cần plugin Plans trong ứng dụng desktop. Lỗi chữ hiển thị sai trong terminal cài đặt CLI trên Windows chưa tái hiện được, nên chưa được sửa trong bản này. Hỏi nhiều nơi cần CLI báo được khi kết thúc lượt; nếu không, câu trả lời sẽ hết thời gian sau 15 phút.',
      },
    ],
  },
  {
    version: '0.2.51',
    videos: [
      { url: 'https://youtu.be/n1NNKBRgR6s', kind: 'landscape' },
      { url: 'https://youtube.com/shorts/u0CUutvy8Pc', kind: 'shorts' },
    ],
    title: {
      'zh-TW': 'Navide bot 指揮上線、美化檢視跟終端一樣好用，記憶體吃緊時自動自救',
      'en-US': 'Navide Bot Commanders, a Formatted View That Works Like Terminal, and Self-Rescue When Memory Runs Short',
      'ja-JP': 'Navide bot のコマンダーが登場、整形表示がターミナルと同じように使えるように、メモリ不足時は自動で立て直し',
      'zh-CN': 'Navide bot 指挥上线、美化视图和终端一样好用，内存吃紧时自动自救',
      'ko-KR': 'Navide bot 커맨더 등장, 터미널처럼 쓰는 서식 보기, 메모리가 부족할 때 스스로 회복',
      'es-ES': 'Comandantes Navide bot, una vista formateada que funciona como la terminal y autorrescate cuando falta memoria',
      'fr-FR': 'Les commandants Navide bot, une vue mise en forme qui fonctionne comme le terminal, et un sauvetage automatique quand la mémoire manque',
      'de-DE': 'Navide-bot-Kommandanten, eine formatierte Ansicht, die wie das Terminal funktioniert, und Selbsthilfe bei knappem Speicher',
      'pt-BR': 'Comandantes Navide bot, uma visualização formatada que funciona como o terminal e autorresgate quando falta memória',
      'ru-RU': 'Командиры Navide bot, оформленный вид, который работает как терминал, и самоспасение при нехватке памяти',
      'vi-VN': 'Chỉ huy Navide bot, chế độ định dạng dùng như Terminal và tự cứu khi thiếu bộ nhớ',
    },
    highlights: [
      {
        'zh-TW': 'Navide bot 指揮：指揮是帶著名字、職責和自己記憶的分格，會記住它派出去的每個子分格。＋選單第一項就是「Navide bot」，也可以在分格的右鍵選單按「升級成指揮」；建立時可選 CLI、模型、帳號、工作區和範本。側欄多了「指揮」分頁（⌘6），列出每個指揮的派工樹和狀態；子分格標題會標出是誰派的。子分格停住時會通知指揮一次，也能一鍵把指揮換到另一個 CLI 或帳號，名字、職責、記憶和綁定都跟著走。',
        'en-US': 'Navide bot commanders: a commander is a pane with a name, a duty and its own memory, and it keeps track of every pane it dispatches. Navide bot is the first entry in the + menu, and a pane’s right-click menu offers Upgrade to commander; creating one lets you pick the CLI, model, account, workspace and a template. A new Commanders tab in the sidebar (⌘6) lists each commander with its dispatch tree and state, and a child pane’s header names who dispatched it. A commander is told once when a child pane stalls, and Swap CLI moves it to another CLI or account in one step, taking its name, duty, memory and bindings along.',
        'ja-JP': 'Navide bot のコマンダー：コマンダーは名前、役割、自分のメモリーを持つペインで、送り出したペインをすべて把握します。＋メニューの先頭が「Navide bot」になり、ペインの右クリックメニューからも「コマンダーに昇格」できます。作成時には CLI、モデル、アカウント、ワークスペース、テンプレートを選べます。サイドバーに「コマンダー」タブ（⌘6）が加わり、各コマンダーの派遣ツリーと状態を一覧できます。子ペインのヘッダーには派遣したコマンダーが表示されます。子ペインが止まるとコマンダーに一度だけ知らせ、「CLI を切り替え」で別の CLI やアカウントへワンステップで移せます。名前、役割、メモリー、バインドもそのまま引き継がれます。',
        'zh-CN': 'Navide bot 指挥：指挥是带着名字、职责和自己记忆的分格，会记住它派出去的每个子分格。＋菜单第一项就是“Navide bot”，也可以在分格的右键菜单点“升级为指挥”；创建时可选 CLI、模型、账号、工作区和模板。侧栏多了“指挥”标签页（⌘6），列出每个指挥的派工树和状态；子分格标题会标出是谁派的。子分格停住时会通知指挥一次，也能一键把指挥换到另一个 CLI 或账号，名字、职责、记忆和绑定都跟着走。',
        'ko-KR': 'Navide bot 커맨더: 커맨더는 이름, 맡은 일, 자기 메모리를 가진 pane이며, 내보낸 pane을 모두 기억합니다. + 메뉴의 첫 항목이 Navide bot이고, pane의 오른쪽 클릭 메뉴에서도 커맨더로 승격할 수 있습니다. 만들 때 CLI, 모델, 계정, 작업 공간, 템플릿을 고를 수 있습니다. 사이드바에 커맨더 탭(⌘6)이 생겨 커맨더마다 파견 트리와 상태를 보여 주고, 하위 pane 머리글에는 누가 보냈는지 표시됩니다. 하위 pane이 멈추면 커맨더에게 한 번 알리고, CLI 전환으로 커맨더를 다른 CLI나 계정으로 한 번에 옮길 수 있으며 이름, 맡은 일, 메모리, 연결이 함께 넘어갑니다.',
        'es-ES': 'Comandantes Navide bot: un comandante es un pane con nombre, una tarea y memoria propia, que sigue cada pane que despacha. Navide bot es la primera opción del menú +, y el menú contextual de un pane ofrece Convertir en comandante; al crearlo eliges la CLI, el modelo, la cuenta, el espacio de trabajo y una plantilla. Una nueva pestaña Commanders en la barra lateral (⌘6) muestra cada comandante con su árbol de tareas y su estado, y la cabecera de un pane hijo dice quién lo despachó. El comandante recibe un aviso cuando un pane hijo se atasca, y Cambiar CLI lo pasa a otra CLI o cuenta en un solo paso, con su nombre, tarea, memoria y vínculos.',
        'fr-FR': 'Commandants Navide bot — un commandant est un pane avec un nom, une mission et sa propre mémoire, qui suit chaque pane qu’il envoie. Navide bot est la première entrée du menu +, et le menu contextuel d’un pane propose Promouvoir en commandant. À la création, vous choisissez la CLI, le modèle, le compte, l’espace de travail et un modèle de départ. Un nouvel onglet Commanders dans la barre latérale (⌘6) montre chaque commandant avec son arbre de tâches et son état, et l’en-tête d’un pane enfant indique qui l’a envoyé. Le commandant est prévenu une fois quand un pane enfant se bloque, et Changer de CLI le déplace vers une autre CLI ou un autre compte en une étape, avec son nom, sa mission, sa mémoire et ses liaisons.',
        'de-DE': 'Navide-bot-Kommandanten: Ein Kommandant ist ein Bereich mit Namen, Aufgabe und eigenem Gedächtnis, der jeden Bereich verfolgt, den er losschickt. Navide bot ist der erste Eintrag im +-Menü, und das Kontextmenü eines Bereichs bietet Zum Kommandanten machen; beim Anlegen wählen Sie CLI, Modell, Konto, Arbeitsbereich und eine Vorlage. Ein neuer Tab Commanders in der Seitenleiste (⌘6) zeigt jeden Kommandanten mit seinem Auftragsbaum und Zustand, und die Kopfzeile eines Unterbereichs nennt, wer ihn losgeschickt hat. Bleibt ein Unterbereich hängen, erfährt der Kommandant es einmal, und CLI wechseln bringt ihn in einem Schritt auf eine andere CLI oder ein anderes Konto, samt Namen, Aufgabe, Gedächtnis und Verknüpfungen.',
        'pt-BR': 'Comandantes Navide bot: um comandante é um pane com nome, uma tarefa e memória própria, que acompanha cada pane que despacha. Navide bot é a primeira opção do menu +, e o menu de contexto de um pane oferece Promover a comandante; ao criar, você escolhe a CLI, o modelo, a conta, o workspace e um modelo pronto. Uma nova aba Commanders na barra lateral (⌘6) lista cada comandante com sua árvore de tarefas e seu estado, e o cabeçalho de um pane filho diz quem o despachou. O comandante é avisado uma vez quando um pane filho trava, e Trocar CLI o leva para outra CLI ou conta em um passo, com nome, tarefa, memória e vínculos.',
        'ru-RU': 'Командиры Navide bot: командир — это панель с именем, задачей и собственной памятью, которая следит за каждой отправленной ею панелью. Navide bot стоит первым в меню +, а в контекстном меню панели есть «Сделать командиром»; при создании выбираются CLI, модель, аккаунт, рабочая область и шаблон. Новая вкладка Commanders на боковой панели (⌘6) показывает каждого командира с деревом поручений и состоянием, а в заголовке дочерней панели видно, кто её отправил. Когда дочерняя панель зависает, командир узнаёт об этом один раз, а «Сменить CLI» за один шаг переносит его на другой CLI или аккаунт вместе с именем, задачей, памятью и привязками.',
        'vi-VN': 'Chỉ huy Navide bot: chỉ huy là một pane có tên, nhiệm vụ và bộ nhớ riêng, theo dõi mọi pane nó giao việc. Navide bot là mục đầu tiên trong menu +, và menu chuột phải của pane có Nâng thành chỉ huy; khi tạo, bạn chọn CLI, mô hình, tài khoản, không gian làm việc và mẫu. Thanh bên có thêm thẻ Commanders (⌘6) liệt kê từng chỉ huy cùng cây giao việc và trạng thái, còn tiêu đề của pane con ghi rõ ai giao việc. Khi một pane con bị kẹt, chỉ huy được báo một lần, và Đổi CLI chuyển chỉ huy sang CLI hoặc tài khoản khác chỉ trong một bước, mang theo tên, nhiệm vụ, bộ nhớ và liên kết.',
      },
      {
        'zh-TW': '美化檢視跟終端一樣好用：「美化」只是換個方式呈現，其他都和終端一模一樣。它會從 CLI 的紀錄補回之前的對話，重載或 --resume 接回後也看得到；可以直接在輸入框打字、貼截圖、拖放檔案；權限與選項提示會變成卡片，按鈕送出的按鍵和終端一樣；Esc、Ctrl+C 和 STOP 照常中斷；狀態列、斜線指令輸出和選單會以即時畫面帶顯示；切換檢視時停在同一輪，右鍵與複製也照終端的樣子。Claude Code、Codex 之外，再有 13 家 CLI 會顯示工具過程；過長的回覆可按「顯示全文」，附圖會顯示縮圖。',
        'en-US': 'The formatted view works like Terminal: Formatted is only a nicer way to show the pane, and everything else is the same. It reads earlier turns back from the CLI’s log, also after a reload or a --resume; you can type in its input box, paste screenshots and drop files; permission and option prompts become cards whose buttons press the same keys as in Terminal; Esc, Ctrl+C and STOP interrupt as usual; the status line, slash-command output and menus show in a live screen strip; switching views keeps the same turn, and right-click and copy behave as in the terminal. Besides Claude Code and Codex, 13 more CLIs show their tool steps; a very long reply offers Show full reply, and attached images show as thumbnails.',
        'ja-JP': '整形表示がターミナルと同じように使えるように：「整形」は見せ方を変えるだけで、それ以外はターミナルとまったく同じです。CLI のログから以前の会話を読み戻すので、再読み込みや --resume のあとでも表示されます。入力欄に直接入力でき、スクリーンショットの貼り付けやファイルのドロップもできます。権限や選択肢の確認はカードになり、ボタンはターミナルと同じキーを送ります。Esc、Ctrl+C、STOP でいつもどおり中断でき、ステータス行、スラッシュコマンドの出力、メニューはライブ画面の帯に表示されます。表示を切り替えても同じターンにとどまり、右クリックやコピーもターミナルと同じです。Claude Code と Codex に加えて 13 の CLI でツールの過程が表示され、長い返答は「全文を表示」で読め、添付画像はサムネイルで表示されます。',
        'zh-CN': '美化视图和终端一样好用：“美化”只是换个方式呈现，其他都和终端一模一样。它会从 CLI 的记录补回之前的对话，重载或 --resume 接回后也看得到；可以直接在输入框打字、粘贴截图、拖放文件；权限与选项提示会变成卡片，按钮发送的按键和终端一样；Esc、Ctrl+C 和 STOP 照常中断；状态栏、斜杠命令输出和菜单会以实时画面条显示；切换视图时停在同一轮，右键与复制也照终端的样子。除 Claude Code、Codex 外，又有 13 家 CLI 会显示工具过程；过长的回复可点“显示全文”，附图会显示缩略图。',
        'ko-KR': '서식 보기를 터미널처럼: 서식은 보여 주는 방식만 다를 뿐 나머지는 터미널과 똑같습니다. CLI 기록에서 이전 대화를 다시 읽어 오므로 새로 고침이나 --resume 뒤에도 보입니다. 입력란에 바로 입력하고 스크린샷을 붙여 넣거나 파일을 끌어다 놓을 수 있습니다. 권한과 선택지 확인은 카드로 바뀌고 버튼은 터미널과 같은 키를 보냅니다. Esc, Ctrl+C, STOP으로 평소처럼 중단하며, 상태 줄, 슬래시 명령 출력, 메뉴는 실시간 화면 띠에 나옵니다. 보기를 바꿔도 같은 턴에 머물고 오른쪽 클릭과 복사도 터미널과 같습니다. Claude Code와 Codex 외에 13개 CLI가 도구 과정을 보여 주고, 아주 긴 답변은 전체 보기로 읽을 수 있으며 첨부 이미지는 미리 보기로 나옵니다.',
        'es-ES': 'La vista formateada funciona como la terminal: Formateada solo muestra el pane de forma más cuidada, y todo lo demás es igual. Recupera los turnos anteriores del registro de la CLI, también tras recargar o tras un --resume; puedes escribir en su cuadro de entrada, pegar capturas y soltar archivos; las preguntas de permisos y opciones se convierten en tarjetas cuyos botones pulsan las mismas teclas que en la terminal; Esc, Ctrl+C y STOP interrumpen como siempre; la línea de estado, la salida de los comandos con barra y los menús aparecen en una franja de pantalla en vivo; al cambiar de vista sigues en el mismo turno, y el clic derecho y la copia funcionan como en la terminal. Además de Claude Code y Codex, otras 13 CLI muestran sus pasos de herramientas; una respuesta muy larga ofrece Mostrar la respuesta completa, y las imágenes adjuntas se ven en miniatura.',
        'fr-FR': 'La vue mise en forme fonctionne comme le terminal — Mise en forme change seulement la présentation du pane, tout le reste est identique. Elle relit les échanges précédents dans le journal de la CLI, y compris après un rechargement ou un --resume. Vous pouvez écrire dans sa zone de saisie, coller des captures et déposer des fichiers. Les demandes d’autorisation et les choix deviennent des cartes dont les boutons envoient les mêmes touches que dans le terminal. Esc, Ctrl+C et STOP interrompent comme d’habitude, et la ligne d’état, la sortie des commandes slash et les menus s’affichent dans une bande d’écran en direct. Changer de vue garde le même échange, et le clic droit et la copie se comportent comme dans le terminal. En plus de Claude Code et Codex, 13 autres CLI montrent leurs étapes d’outils, une très longue réponse propose Afficher la réponse complète, et les images jointes apparaissent en vignettes.',
        'de-DE': 'Die formatierte Ansicht funktioniert wie das Terminal: Formatiert stellt den Bereich nur schöner dar, alles andere ist gleich. Sie liest frühere Runden aus dem Protokoll der CLI zurück, auch nach einem Neuladen oder --resume; Sie können in ihr Eingabefeld tippen, Bildschirmfotos einfügen und Dateien ablegen; Berechtigungs- und Auswahlabfragen werden zu Karten, deren Schaltflächen dieselben Tasten drücken wie im Terminal; Esc, Ctrl+C und STOP unterbrechen wie gewohnt; Statuszeile, Ausgabe von Slash-Befehlen und Menüs erscheinen in einem Live-Bildschirmstreifen; beim Umschalten bleibt dieselbe Runde im Blick, und Rechtsklick und Kopieren verhalten sich wie im Terminal. Neben Claude Code und Codex zeigen 13 weitere CLIs ihre Werkzeugschritte; eine sehr lange Antwort bietet Ganze Antwort anzeigen, und angehängte Bilder erscheinen als Vorschaubilder.',
        'pt-BR': 'A visualização formatada funciona como o terminal: Formatada só mostra o pane de um jeito mais caprichado, e todo o resto é igual. Ela recupera as interações anteriores do registro da CLI, também depois de recarregar ou de um --resume; você pode digitar na caixa de entrada, colar capturas de tela e soltar arquivos; pedidos de permissão e de opções viram cartões cujos botões pressionam as mesmas teclas do terminal; Esc, Ctrl+C e STOP interrompem como sempre; a linha de status, a saída dos comandos com barra e os menus aparecem numa faixa de tela ao vivo; trocar de visualização mantém a mesma interação, e o clique direito e a cópia funcionam como no terminal. Além de Claude Code e Codex, mais 13 CLIs mostram suas etapas de ferramentas; uma resposta muito longa oferece Mostrar resposta completa, e imagens anexadas aparecem em miniatura.',
        'ru-RU': 'Оформленный вид работает как терминал: «Оформленный» лишь показывает панель аккуратнее, а всё остальное то же самое. Он подгружает прежние ходы из журнала CLI, в том числе после перезагрузки или --resume; можно печатать в его поле ввода, вставлять снимки экрана и перетаскивать файлы; запросы разрешений и выбора превращаются в карточки, кнопки которых нажимают те же клавиши, что и в терминале; Esc, Ctrl+C и STOP прерывают как обычно; строка состояния, вывод слеш-команд и меню показываются в полосе живого экрана; при переключении вида вы остаётесь на том же ходе, а правый клик и копирование ведут себя как в терминале. Помимо Claude Code и Codex, ещё 13 CLI показывают шаги инструментов; у очень длинного ответа есть «Показать ответ целиком», а вложенные изображения видны как миниатюры.',
        'vi-VN': 'Chế độ định dạng dùng như Terminal: Định dạng chỉ trình bày pane đẹp hơn, còn lại đều giống hệt Terminal. Nó đọc lại các lượt trước từ nhật ký của CLI, kể cả sau khi tải lại hoặc --resume; bạn có thể gõ vào ô nhập, dán ảnh chụp màn hình và thả tệp; các hỏi đáp về quyền và lựa chọn thành thẻ, nút trên thẻ bấm đúng các phím như trong Terminal; Esc, Ctrl+C và STOP ngắt như thường; dòng trạng thái, kết quả lệnh gạch chéo và menu hiện trong dải màn hình trực tiếp; khi chuyển chế độ vẫn ở đúng lượt đó, còn chuột phải và sao chép giống Terminal. Ngoài Claude Code và Codex, thêm 13 CLI hiển thị các bước công cụ; câu trả lời rất dài có nút Xem toàn văn, và ảnh đính kèm hiện dạng ảnh thu nhỏ.',
      },
      {
        'zh-TW': '帳號只留一份：每個 Claude 帳號只保存一份登入，放在自己的帳號資料夾，主力帳號直接用 ~/.claude；切換帳號或額度用完自動切換時，分格會原地重開並接續對話，名稱、捲動紀錄、Telegram 綁定、排程和派工樹都不變，登入到期前 7 天和 2 天也會提醒。Navide 市集的開發者帳號和 Testplace 也不再另外登入，直接沿用你的 Navide Cloud 帳號，在背景自動續期；登出 Navide Cloud 時會一併撤銷。「設定 → Navide Cloud」最上方有帳號卡；新的「本機帳號」頁列出這台電腦保存的各種憑證和存放位置，不顯示任何秘密。登入失效時，視窗和主 bot 的私訊（含 Telegram）都會通知一次，附［重新登入］。',
        'en-US': 'One Navide Cloud account, one login per Claude account: each Claude account keeps a single login in its own account folder, and your main account uses ~/.claude directly. Switching accounts, by hand or when a quota runs out, restarts the pane in place and continues the conversation, keeping its name, scrollback, Telegram binding, schedules and dispatch tree, and you are reminded 7 and 2 days before a login ends. The Navide Marketplace developer account and Testplace no longer have their own sign-in either; they use your Navide Cloud account and renew in the background, and signing out of Navide Cloud revokes them too. Settings → Navide Cloud opens with an account card, and a new Local accounts page lists the credentials this computer keeps and where, without showing any secret. When a sign-in lapses, the window and the main bot’s direct chat (Telegram included) tell you once, with [Sign in again].',
        'ja-JP': 'ログインはひとつだけに：Claude アカウントごとにログインを 1 つだけ、そのアカウント自身のフォルダーに保存し、メインのアカウントは ~/.claude をそのまま使います。手動でも使用量切れの自動切り替えでも、アカウントを切り替えるとペインはその場で再起動して会話を続け、名前、スクロール履歴、Telegram の連携、スケジュール、派遣ツリーはそのままです。ログインの期限の 7 日前と 2 日前にもお知らせします。また、Navide マーケットプレイスの開発者アカウントと Testplace は個別のサインインがなくなり、Navide Cloud アカウントをそのまま使って裏で自動更新します。Navide Cloud からサインアウトすると、これらもまとめて取り消されます。「設定 → Navide Cloud」の先頭にアカウントカードが付き、新しい「ローカルアカウント」ページでは、このコンピューターが保存している認証情報と保存場所を一覧できます（秘密そのものは表示しません）。サインインが切れたときは、ウィンドウとメイン bot の DM（Telegram を含む）で一度だけ［もう一度サインイン］付きでお知らせします。',
        'zh-CN': '账号只留一份：每个 Claude 账号只保存一份登录，放在自己的账号文件夹，主力账号直接用 ~/.claude；切换账号或额度用完自动切换时，分格会原地重开并接续对话，名称、滚动记录、Telegram 绑定、计划任务和派工树都不变，登录到期前 7 天和 2 天也会提醒。Navide 市场的开发者账号和 Testplace 也不再另外登录，直接沿用你的 Navide Cloud 账号，在后台自动续期；退出 Navide Cloud 时会一并撤销。“设置 → Navide Cloud”最上方有账号卡片；新的“本机账号”页列出这台电脑保存的各种凭证和存放位置，不显示任何秘密。登录失效时，窗口和主 bot 的私信（含 Telegram）都会通知一次，附［重新登录］。',
        'ko-KR': '로그인은 하나만: Claude 계정마다 로그인을 하나만 그 계정 폴더에 보관하고, 주 계정은 ~/.claude를 그대로 씁니다. 직접 바꾸든 한도가 다 되어 자동으로 바뀌든 계정을 바꾸면 pane이 그 자리에서 다시 시작해 대화를 이어 가며, 이름, 스크롤 기록, Telegram 연결, 예약 작업, 파견 트리는 그대로입니다. 로그인이 끝나기 7일 전과 2일 전에도 알려 드립니다. 또한 Navide 마켓플레이스 개발자 계정과 Testplace는 따로 로그인하지 않고 Navide Cloud 계정을 그대로 쓰며 백그라운드에서 자동으로 갱신됩니다. Navide Cloud에서 로그아웃하면 이것들도 함께 취소됩니다. 설정 → Navide Cloud 맨 위에 계정 카드가 생겼고, 새 로컬 계정 페이지는 이 컴퓨터가 보관하는 자격 증명과 보관 위치를 보여 주되 비밀 자체는 보여 주지 않습니다. 로그인이 만료되면 창과 메인 bot의 개인 채팅(Telegram 포함)에서 [다시 로그인]과 함께 한 번 알려 드립니다.',
        'es-ES': 'Una sola cuenta de Navide Cloud y un solo inicio de sesión por cuenta de Claude: cada cuenta de Claude guarda un único inicio de sesión en su propia carpeta, y tu cuenta principal usa ~/.claude directamente. Al cambiar de cuenta, a mano o cuando se agota una cuota, el pane se reinicia en su sitio y sigue la conversación, con su nombre, historial de desplazamiento, vínculo de Telegram, tareas programadas y árbol de tareas, y se te avisa 7 y 2 días antes de que caduque un inicio de sesión. Además, la cuenta de desarrollador del Navide Marketplace y Testplace ya no tienen su propio inicio de sesión; usan tu cuenta de Navide Cloud y se renuevan en segundo plano, y al cerrar sesión en Navide Cloud también se revocan. Ajustes → Navide Cloud empieza con una tarjeta de la cuenta, y una nueva página Cuentas locales muestra las credenciales que guarda este equipo y dónde, sin mostrar ningún secreto. Cuando caduca un inicio de sesión, la ventana y el chat directo del bot principal (Telegram incluido) te avisan una vez, con [Volver a iniciar sesión].',
        'fr-FR': 'Un seul compte Navide Cloud, une seule connexion par compte Claude — chaque compte Claude garde une seule connexion dans son propre dossier, et votre compte principal utilise directement ~/.claude. Changer de compte, à la main ou quand un quota est épuisé, redémarre le pane sur place et reprend la conversation, avec son nom, son historique de défilement, sa liaison Telegram, ses tâches planifiées et son arbre de tâches, et vous êtes prévenu 7 jours puis 2 jours avant la fin d’une connexion. De plus, le compte développeur du Navide Marketplace et Testplace n’ont plus de connexion à part. Ils utilisent votre compte Navide Cloud et se renouvellent en arrière-plan, et la déconnexion de Navide Cloud les révoque aussi. Réglages → Navide Cloud s’ouvre sur une carte du compte, et une nouvelle page Comptes locaux liste les identifiants que garde cet ordinateur et leur emplacement, sans montrer aucun secret. Quand une connexion expire, la fenêtre et la discussion directe du bot principal (Telegram compris) vous préviennent une fois, avec [Se reconnecter].',
        'de-DE': 'Ein Navide-Cloud-Konto, eine Anmeldung pro Claude-Konto: Jedes Claude-Konto behält genau eine Anmeldung in seinem eigenen Kontoordner, und Ihr Hauptkonto nutzt ~/.claude direkt. Ein Kontowechsel, ob von Hand oder wenn ein Kontingent aufgebraucht ist, startet den Bereich an Ort und Stelle neu und setzt das Gespräch fort, mit Namen, Verlauf, Telegram-Verknüpfung, Zeitplänen und Auftragsbaum, und 7 sowie 2 Tage vor dem Ende einer Anmeldung werden Sie erinnert. Außerdem: Das Entwicklerkonto im Navide Marketplace und Testplace haben keine eigene Anmeldung mehr; sie nutzen Ihr Navide-Cloud-Konto und verlängern sich im Hintergrund, und eine Abmeldung von Navide Cloud widerruft sie mit. Einstellungen → Navide Cloud beginnt mit einer Kontokarte, und eine neue Seite Lokale Konten listet, welche Zugangsdaten dieser Computer wo aufbewahrt, ohne ein Geheimnis zu zeigen. Läuft eine Anmeldung ab, sagen das Fenster und der Direktchat des Haupt-Bots (auch Telegram) es einmal, mit [Erneut anmelden].',
        'pt-BR': 'Uma só conta Navide Cloud e um só login por conta do Claude: cada conta do Claude guarda um único login na própria pasta, e sua conta principal usa ~/.claude diretamente. Trocar de conta, à mão ou quando uma cota acaba, reinicia o pane no lugar e continua a conversa, mantendo nome, histórico de rolagem, vínculo do Telegram, agendamentos e árvore de tarefas, e você é avisado 7 e 2 dias antes de um login expirar. Além disso, a conta de desenvolvedor do Navide Marketplace e o Testplace não têm mais login próprio; usam sua conta Navide Cloud e se renovam em segundo plano, e sair do Navide Cloud também os revoga. Configurações → Navide Cloud abre com um cartão da conta, e uma nova página Contas locais lista as credenciais que este computador guarda e onde, sem mostrar nenhum segredo. Quando um login expira, a janela e o chat direto do bot principal (Telegram incluído) avisam uma vez, com [Entrar novamente].',
        'ru-RU': 'Один аккаунт Navide Cloud и один вход на каждый аккаунт Claude: каждый аккаунт Claude хранит ровно один вход в собственной папке, а основной аккаунт использует ~/.claude напрямую. При смене аккаунта, вручную или когда кончилась квота, панель перезапускается на месте и продолжает разговор, сохраняя имя, историю прокрутки, привязку Telegram, расписания и дерево поручений, а за 7 и за 2 дня до окончания входа приходит напоминание. Кроме того, аккаунт разработчика в Navide Marketplace и Testplace больше не требуют отдельного входа; они используют ваш аккаунт Navide Cloud и продлеваются в фоне, а выход из Navide Cloud отзывает и их. Раздел «Настройки → Navide Cloud» начинается с карточки аккаунта, а новая страница «Локальные аккаунты» показывает, какие учётные данные хранит этот компьютер и где, не раскрывая ни одного секрета. Когда вход истекает, окно и личный чат главного бота (включая Telegram) сообщают об этом один раз, с кнопкой [Войти снова].',
        'vi-VN': 'Một tài khoản Navide Cloud, mỗi tài khoản Claude một lần đăng nhập: mỗi tài khoản Claude chỉ giữ một phiên đăng nhập trong thư mục riêng của nó, còn tài khoản chính dùng thẳng ~/.claude. Khi đổi tài khoản, bằng tay hoặc khi hết hạn mức, pane khởi động lại tại chỗ và tiếp tục cuộc trò chuyện, giữ nguyên tên, lịch sử cuộn, liên kết Telegram, lịch hẹn và cây giao việc, và bạn được nhắc 7 ngày và 2 ngày trước khi phiên đăng nhập hết hạn. Ngoài ra, tài khoản nhà phát triển trên Navide Marketplace và Testplace không còn đăng nhập riêng; chúng dùng tài khoản Navide Cloud của bạn và tự gia hạn ở nền, và khi đăng xuất Navide Cloud thì chúng cũng bị thu hồi. Cài đặt → Navide Cloud mở đầu bằng thẻ tài khoản, và trang Tài khoản cục bộ mới liệt kê các thông tin xác thực máy này lưu và nơi lưu, không hiển thị bí mật nào. Khi một phiên đăng nhập hết hạn, cửa sổ và cuộc trò chuyện riêng của bot chính (kể cả Telegram) báo một lần, kèm [Đăng nhập lại].',
      },
      {
        'zh-TW': '記憶體吃緊時自救：狀態列會顯示記憶體壓力（正常、警告、危急），危急時存下診斷快照，並在主 bot 的聊天室（含 Telegram）列出最吃記憶體的 5 個分格，附［回收閒置分格］按鈕。記憶體持續吃緊時，會自動回收閒置最久、已經完成的分格，回收後仍是一張點一下就能接回的卡片；標成重工作的排程會延後到記憶體恢復再跑；卡住不動的子程序會提醒啟動它的分格。主程式被系統暫停時也會通知，關機時會分批結束 CLI，不再留下孤兒程序。各項開關都在「設定 → 一般 → 資源限制」。',
        'en-US': 'Self-rescue when memory runs short: the status bar shows memory pressure (normal, warning, critical). When it turns critical, Navide saves a diagnostic snapshot and tells the main bot’s chat (Telegram included) which 5 panes use the most, with a [Reclaim idle panes] button. If memory stays short, Navide reclaims the panes that have been idle and finished longest, each left as a card you click to resume; scheduled jobs marked heavy wait until memory recovers; a child process that has stopped making progress is reported to the pane that started it. Navide also tells you when the system suspends its main process, and a quit now ends CLIs in batches so none are left behind. The switches are in Settings → General → Resource limits.',
        'ja-JP': 'メモリー不足のときの立て直し：ステータスバーにメモリーの逼迫度（正常、警告、危険）を表示します。危険になると診断スナップショットを保存し、メイン bot のチャット（Telegram を含む）に、メモリーを最も使っているペイン 5 つを［アイドルのペインを回収］ボタン付きで知らせます。逼迫が続くと、アイドルで作業を終えてから最も長いペインを自動で回収します。回収したペインはクリックで再開できるカードとして残ります。重い処理として印を付けたスケジュールはメモリーが戻るまで待ち、進まなくなった子プロセスは起動したペインに知らせます。メインプロセスがシステムに一時停止されたときもお知らせし、終了時は CLI を分けて止めるので取り残されたプロセスが残りません。スイッチは「設定 → 一般 → リソース制限」にあります。',
        'zh-CN': '内存吃紧时自救：状态栏会显示内存压力（正常、警告、危急），危急时保存诊断快照，并在主 bot 的聊天室（含 Telegram）列出最占内存的 5 个分格，附［回收空闲分格］按钮。内存持续吃紧时，会自动回收空闲最久、已经完成的分格，回收后仍是一张点一下就能接回的卡片；标为重任务的计划任务会推迟到内存恢复再运行；卡住不动的子进程会提醒启动它的分格。主程序被系统暂停时也会通知，退出时会分批结束 CLI，不再留下孤儿进程。各项开关都在“设置 → 通用 → 资源限制”。',
        'ko-KR': '메모리가 부족할 때 스스로 회복: 상태 표시줄에 메모리 압박(정상, 경고, 위험)이 표시됩니다. 위험이 되면 진단 스냅숏을 저장하고, 메인 bot 채팅(Telegram 포함)에 메모리를 가장 많이 쓰는 pane 5개를 [유휴 pane 회수] 버튼과 함께 알립니다. 부족이 계속되면 가장 오래 유휴 상태로 작업을 마친 pane을 자동으로 회수하며, 회수된 pane은 클릭하면 다시 이어지는 카드로 남습니다. 무거운 작업으로 표시한 예약 작업은 메모리가 돌아올 때까지 기다리고, 진행이 멈춘 하위 프로세스는 그것을 시작한 pane에 알립니다. 시스템이 메인 프로세스를 일시 중지했을 때도 알리고, 종료할 때는 CLI를 나눠서 끝내 남는 프로세스가 없습니다. 스위치는 설정 → 일반 → 리소스 제한에 있습니다.',
        'es-ES': 'Autorrescate cuando falta memoria: la barra de estado muestra la presión de memoria (normal, aviso, crítica). Cuando pasa a crítica, Navide guarda una instantánea de diagnóstico y avisa en el chat del bot principal (Telegram incluido) de los 5 panes que más usan, con un botón [Recuperar panes inactivos]. Si la falta de memoria sigue, Navide recupera los panes que llevan más tiempo inactivos y terminados, que quedan como una tarjeta que reanudas con un clic; las tareas programadas marcadas como pesadas esperan a que se recupere la memoria; y un proceso hijo que ya no avanza se notifica al pane que lo inició. Navide también avisa cuando el sistema suspende su proceso principal, y al salir cierra las CLI por tandas para que no quede ninguna suelta. Los interruptores están en Ajustes → General → Límites de recursos.',
        'fr-FR': 'Sauvetage automatique quand la mémoire manque — la barre d’état montre la pression mémoire (normale, alerte, critique). Quand elle devient critique, Navide enregistre un instantané de diagnostic et indique dans la discussion du bot principal (Telegram compris) les 5 panes qui en consomment le plus, avec un bouton [Récupérer les panes inactifs]. Si la mémoire reste juste, Navide récupère les panes inactifs et terminés depuis le plus longtemps, qui restent sous forme de carte à reprendre d’un clic. Les tâches planifiées marquées comme lourdes attendent que la mémoire revienne, et un processus enfant qui n’avance plus est signalé au pane qui l’a lancé. Navide prévient aussi quand le système suspend son processus principal, et la fermeture arrête les CLI par vagues pour n’en laisser aucune derrière. Les interrupteurs sont dans Réglages → Général → Limites de ressources.',
        'de-DE': 'Selbsthilfe bei knappem Speicher: Die Statusleiste zeigt den Speicherdruck (normal, Warnung, kritisch). Wird er kritisch, speichert Navide eine Diagnose-Momentaufnahme und nennt im Chat des Haupt-Bots (auch Telegram) die 5 Bereiche, die am meisten belegen, mit einer Schaltfläche [Untätige Bereiche freigeben]. Bleibt der Speicher knapp, gibt Navide die am längsten untätigen, fertigen Bereiche frei; jeder bleibt als Karte, die Sie per Klick fortsetzen. Als schwer markierte geplante Aufgaben warten, bis der Speicher sich erholt, und ein Kindprozess, der nicht mehr vorankommt, wird dem Bereich gemeldet, der ihn gestartet hat. Navide sagt auch Bescheid, wenn das System seinen Hauptprozess anhält, und beim Beenden werden CLIs in Gruppen gestoppt, sodass keine zurückbleiben. Die Schalter finden Sie unter Einstellungen → Allgemein → Ressourcengrenzen.',
        'pt-BR': 'Autorresgate quando falta memória: a barra de status mostra a pressão de memória (normal, alerta, crítica). Quando fica crítica, o Navide salva um instantâneo de diagnóstico e avisa no chat do bot principal (Telegram incluído) quais 5 panes usam mais, com um botão [Recuperar panes ociosos]. Se a memória continuar curta, o Navide recupera os panes ociosos e concluídos há mais tempo, que ficam como um cartão que você retoma com um clique; tarefas agendadas marcadas como pesadas esperam a memória se recuperar; e um processo filho que parou de avançar é informado ao pane que o iniciou. O Navide também avisa quando o sistema suspende o processo principal, e ao sair encerra as CLIs em lotes para não deixar nenhuma para trás. Os interruptores ficam em Configurações → Geral → Limites de recursos.',
        'ru-RU': 'Самоспасение при нехватке памяти: в строке состояния показано давление на память (норма, предупреждение, критично). Когда оно становится критичным, Navide сохраняет диагностический снимок и сообщает в чат главного бота (включая Telegram), какие 5 панелей занимают больше всего, с кнопкой [Освободить простаивающие панели]. Если памяти по-прежнему мало, Navide освобождает панели, которые дольше всех простаивают и уже закончили работу; каждая остаётся карточкой, которую можно возобновить щелчком. Запланированные задачи с пометкой «тяжёлая» ждут, пока память восстановится, а о дочернем процессе, который перестал продвигаться, узнаёт запустившая его панель. Navide также сообщает, когда система приостанавливает его главный процесс, а при выходе завершает CLI партиями, чтобы ни один не остался висеть. Переключатели — в разделе «Настройки → Общие → Ограничения ресурсов».',
        'vi-VN': 'Tự cứu khi thiếu bộ nhớ: thanh trạng thái hiển thị mức áp lực bộ nhớ (bình thường, cảnh báo, nguy cấp). Khi chuyển sang nguy cấp, Navide lưu một ảnh chụp chẩn đoán và báo trong cuộc trò chuyện của bot chính (kể cả Telegram) 5 pane dùng nhiều nhất, kèm nút [Thu hồi pane rảnh]. Nếu bộ nhớ vẫn thiếu, Navide thu hồi các pane đã rảnh và xong việc lâu nhất, mỗi pane vẫn còn là một thẻ bấm vào để tiếp tục; các tác vụ hẹn giờ được đánh dấu nặng sẽ chờ đến khi bộ nhớ hồi lại; tiến trình con không còn tiến triển sẽ được báo cho pane đã khởi chạy nó. Navide cũng báo khi hệ thống tạm dừng tiến trình chính, và khi thoát sẽ dừng CLI theo từng đợt để không bỏ sót tiến trình nào. Các công tắc nằm ở Cài đặt → Chung → Giới hạn tài nguyên.',
      },
      {
        'zh-TW': '通知講 11 種語言：Telegram 與其他聊天室的通知、狀態用語和錯誤訊息，原本固定是繁體中文，現在都跟隨 Navide 的介面語言；Telegram bot 的錯誤會在括號裡保留英文原文，方便查詢。中文介面也統一把 pane 叫做「分格」、子視窗改叫「子分格」。',
        'en-US': 'Notices in 11 languages: notices, status words and errors from Telegram and other chats, which were always in Traditional Chinese, now follow Navide’s UI language; Telegram bot errors keep the English original in brackets so you can look them up. The Chinese UI also calls a pane 分格 everywhere, and a child pane 子分格.',
        'ja-JP': '通知が 11 言語に：Telegram などのチャットからの通知、状態の言葉、エラーは、これまで繁体字中国語に固定でしたが、Navide の表示言語に合わせるようになりました。Telegram bot のエラーは、調べやすいよう英語の原文を括弧内に残します。',
        'zh-CN': '通知讲 11 种语言：Telegram 与其他聊天室的通知、状态用语和错误信息，原本固定是繁体中文，现在都跟随 Navide 的界面语言；Telegram bot 的错误会在括号里保留英文原文，方便查询。中文界面也统一把 pane 叫做“分格”、子窗口改叫“子分格”。',
        'ko-KR': '알림을 11개 언어로: Telegram 등 채팅의 알림, 상태 문구, 오류는 지금까지 번체 중국어로 고정이었지만, 이제 Navide의 UI 언어를 따릅니다. Telegram bot 오류는 찾아보기 쉽도록 영어 원문을 괄호 안에 남깁니다.',
        'es-ES': 'Avisos en 11 idiomas: los avisos, las palabras de estado y los errores de Telegram y otros chats, que siempre salían en chino tradicional, ahora siguen el idioma de la interfaz de Navide; los errores del bot de Telegram conservan el original en inglés entre corchetes para que puedas buscarlos.',
        'fr-FR': 'Des avis en 11 langues — les avis, les mots d’état et les erreurs de Telegram et des autres discussions, toujours en chinois traditionnel jusqu’ici, suivent désormais la langue de l’interface de Navide. Les erreurs du bot Telegram gardent l’original anglais entre crochets pour que vous puissiez les rechercher.',
        'de-DE': 'Hinweise in 11 Sprachen: Hinweise, Statuswörter und Fehler aus Telegram und anderen Chats, bisher immer auf traditionellem Chinesisch, folgen jetzt der Oberflächensprache von Navide; Fehler des Telegram-Bots behalten das englische Original in Klammern, damit Sie danach suchen können.',
        'pt-BR': 'Avisos em 11 idiomas: avisos, palavras de status e erros do Telegram e de outros chats, que sempre vinham em chinês tradicional, agora seguem o idioma da interface do Navide; os erros do bot do Telegram mantêm o original em inglês entre colchetes para você poder pesquisar.',
        'ru-RU': 'Уведомления на 11 языках: уведомления, слова состояния и ошибки из Telegram и других чатов, которые всегда были на традиционном китайском, теперь следуют языку интерфейса Navide; ошибки бота Telegram сохраняют английский оригинал в скобках, чтобы его можно было найти.',
        'vi-VN': 'Thông báo bằng 11 ngôn ngữ: thông báo, từ ngữ trạng thái và lỗi từ Telegram và các kênh trò chuyện khác, trước đây luôn bằng tiếng Trung phồn thể, nay theo ngôn ngữ giao diện của Navide; lỗi của bot Telegram giữ nguyên bản tiếng Anh trong ngoặc để bạn tra cứu.',
      },
      {
        'zh-TW': '已知限制：Navide bot 目前只能開在這台電腦，指揮的記憶只存在本機、不同步；指揮介面只有繁中、簡中、日文、韓文和英文，其他語言暫時顯示英文。美化檢視裡，Aider 只顯示部分工具過程，Cursor 的工具過程和 Copilot 的 session-store 模式只能從即時畫面帶看；Claude Code、Codex、Qwen Code、Aider 以外的 CLI，輸入框還不會讀回 CLI 的內容。自動回收目前沒有「釘選」可排除特定分格。',
        'en-US': 'Known limitations: a Navide bot runs on this computer only, and a commander’s memory stays on this computer and is not synced; the commander UI is in Traditional and Simplified Chinese, Japanese, Korean and English, and shows English in the other languages for now. In the formatted view, Aider shows only some of its tool steps, and Cursor’s tool steps and Copilot in its session-store mode show only in the live screen strip; for CLIs other than Claude Code, Codex, Qwen Code and Aider, the input box does not read the CLI’s line back yet. Automatic reclaim has no way yet to pin a pane so it is never reclaimed.',
        'ja-JP': '既知の制限：Navide bot は今のところこのコンピューターでしか動かせず、コマンダーのメモリーはこのコンピューターだけに保存され、同期されません。コマンダーの画面は繁体字中国語、簡体字中国語、日本語、韓国語、英語のみで、ほかの言語では当面英語で表示されます。整形表示では、Aider はツールの過程の一部だけを表示し、Cursor のツールの過程と Copilot の session-store モードはライブ画面の帯でしか見られません。Claude Code、Codex、Qwen Code、Aider 以外の CLI では、入力欄がまだ CLI の入力内容を読み戻しません。自動回収には、特定のペインを対象外にする「ピン留め」がまだありません。',
        'zh-CN': '已知限制：Navide bot 目前只能开在这台电脑，指挥的记忆只存在本机、不同步；指挥界面只有繁中、简中、日文、韩文和英文，其他语言暂时显示英文。美化视图里，Aider 只显示部分工具过程，Cursor 的工具过程和 Copilot 的 session-store 模式只能从实时画面条看；Claude Code、Codex、Qwen Code、Aider 以外的 CLI，输入框还不会读回 CLI 的内容。自动回收目前没有“固定”可排除特定分格。',
        'ko-KR': '알려진 제한: Navide bot은 지금은 이 컴퓨터에서만 실행되며, 커맨더의 메모리는 이 컴퓨터에만 저장되고 동기화되지 않습니다. 커맨더 화면은 번체·간체 중국어, 일본어, 한국어, 영어로만 되어 있고 다른 언어에서는 당분간 영어로 나옵니다. 서식 보기에서 Aider는 도구 과정의 일부만 보여 주며, Cursor의 도구 과정과 Copilot의 session-store 모드는 실시간 화면 띠에서만 볼 수 있습니다. Claude Code, Codex, Qwen Code, Aider 외의 CLI는 입력란이 아직 CLI 내용을 다시 읽어 오지 않습니다. 자동 회수에는 특정 pane을 제외하는 고정 기능이 아직 없습니다.',
        'es-ES': 'Limitaciones conocidas: un Navide bot solo funciona en este equipo, y la memoria de un comandante se queda en este equipo y no se sincroniza; la interfaz de comandantes está en chino tradicional y simplificado, japonés, coreano e inglés, y por ahora aparece en inglés en los demás idiomas. En la vista formateada, Aider muestra solo parte de sus pasos de herramientas, y los pasos de Cursor y Copilot en modo session-store solo se ven en la franja de pantalla en vivo; en las CLI que no son Claude Code, Codex, Qwen Code ni Aider, el cuadro de entrada todavía no lee la línea de la CLI. La recuperación automática aún no permite fijar un pane para que nunca se recupere.',
        'fr-FR': 'Limitations connues — un Navide bot ne fonctionne que sur cet ordinateur, et la mémoire d’un commandant reste sur cet ordinateur sans être synchronisée. L’interface des commandants existe en chinois traditionnel et simplifié, japonais, coréen et anglais, et s’affiche en anglais dans les autres langues pour l’instant. Dans la vue mise en forme, Aider ne montre qu’une partie de ses étapes d’outils, et les étapes de Cursor ainsi que Copilot en mode session-store ne sont visibles que dans la bande d’écran en direct. Pour les CLI autres que Claude Code, Codex, Qwen Code et Aider, la zone de saisie ne relit pas encore la ligne de la CLI. La récupération automatique ne permet pas encore d’épingler un pane pour qu’il ne soit jamais récupéré.',
        'de-DE': 'Bekannte Einschränkungen: Ein Navide bot läuft nur auf diesem Computer, und das Gedächtnis eines Kommandanten bleibt auf diesem Computer und wird nicht synchronisiert; die Kommandanten-Oberfläche gibt es auf traditionellem und vereinfachtem Chinesisch, Japanisch, Koreanisch und Englisch, in den anderen Sprachen vorerst auf Englisch. In der formatierten Ansicht zeigt Aider nur einen Teil seiner Werkzeugschritte, und die Werkzeugschritte von Cursor sowie Copilot im session-store-Modus sind nur im Live-Bildschirmstreifen zu sehen; bei anderen CLIs als Claude Code, Codex, Qwen Code und Aider liest das Eingabefeld die Zeile der CLI noch nicht zurück. Die automatische Freigabe bietet noch keine Möglichkeit, einen Bereich anzuheften, damit er nie freigegeben wird.',
        'pt-BR': 'Limitações conhecidas: um Navide bot só roda neste computador, e a memória de um comandante fica neste computador e não é sincronizada; a interface de comandantes está em chinês tradicional e simplificado, japonês, coreano e inglês, e por enquanto aparece em inglês nos outros idiomas. Na visualização formatada, o Aider mostra só parte das etapas de ferramentas, e as etapas do Cursor e o Copilot no modo session-store só aparecem na faixa de tela ao vivo; nas CLIs além de Claude Code, Codex, Qwen Code e Aider, a caixa de entrada ainda não lê de volta a linha da CLI. A recuperação automática ainda não permite fixar um pane para que ele nunca seja recuperado.',
        'ru-RU': 'Известные ограничения: Navide bot работает только на этом компьютере, а память командира хранится на этом компьютере и не синхронизируется; интерфейс командиров есть на традиционном и упрощённом китайском, японском, корейском и английском, а на остальных языках пока показывается по-английски. В оформленном виде Aider показывает лишь часть шагов инструментов, а шаги Cursor и Copilot в режиме session-store видны только в полосе живого экрана; у CLI, кроме Claude Code, Codex, Qwen Code и Aider, поле ввода пока не считывает строку CLI. В автоматическом освобождении пока нельзя закрепить панель, чтобы её никогда не освобождали.',
        'vi-VN': 'Hạn chế đã biết: Navide bot hiện chỉ chạy trên máy này, và bộ nhớ của chỉ huy chỉ lưu trên máy này, không đồng bộ; giao diện chỉ huy có tiếng Trung phồn thể và giản thể, tiếng Nhật, tiếng Hàn và tiếng Anh, các ngôn ngữ khác tạm hiển thị tiếng Anh. Trong chế độ định dạng, Aider chỉ hiện một phần các bước công cụ, còn các bước của Cursor và Copilot ở chế độ session-store chỉ xem được trong dải màn hình trực tiếp; với các CLI ngoài Claude Code, Codex, Qwen Code và Aider, ô nhập chưa đọc lại dòng của CLI. Tính năng tự thu hồi chưa có cách ghim một pane để nó không bao giờ bị thu hồi.',
      },
    ],
  },
  {
    version: '0.2.50',
    title: {
      'zh-TW': '分格多了美化檢視：AI 回覆排成 Markdown、程式碼上色並可一鍵複製，另有 Telegram 代理卡頓修正',
      'en-US': 'A Formatted View for Panes: Agent Replies as Markdown With Highlighted, Copyable Code, Plus a Telegram Proxy Stall Fix',
      'ja-JP': 'ペインに整形表示：エージェントの返答を Markdown で表示し、コードは色分けしてワンクリックでコピー、Telegram のプロキシによる停止も修正',
      'zh-CN': '分格新增美化视图：AI 回复排成 Markdown、代码高亮并可一键复制，另有 Telegram 代理卡顿修正',
      'ko-KR': 'pane에 서식 보기 추가: 에이전트 답변을 Markdown으로, 코드는 강조 표시하고 한 번에 복사, Telegram 프록시 멈춤 수정까지',
      'es-ES': 'Una vista formateada para los panes: respuestas del agente en Markdown con código resaltado y copiable, además de una corrección de bloqueos del proxy de Telegram',
      'fr-FR': 'Une vue mise en forme pour les panes — réponses de l’agent en Markdown avec du code coloré et copiable, et la fin des blocages liés au proxy de Telegram',
      'de-DE': 'Eine formatierte Ansicht für Bereiche: Agent-Antworten als Markdown mit hervorgehobenem, kopierbarem Code, dazu eine Korrektur für Telegram-Proxy-Hänger',
      'pt-BR': 'Uma visualização formatada para os panes: respostas do agente em Markdown com código destacado e copiável, além de uma correção de travamentos do proxy do Telegram',
      'ru-RU': 'Оформленный вид для панелей: ответы агента в Markdown с подсветкой и копированием кода, а также исправление зависаний из-за прокси Telegram',
      'vi-VN': 'Chế độ định dạng cho pane: câu trả lời của agent hiển thị dạng Markdown, mã được tô màu và sao chép một chạm, kèm sửa lỗi đứng do proxy của Telegram',
    },
    highlights: [
      {
        'zh-TW': '美化檢視：CLI 分格的標題列多了「終端｜美化」切換，預設是終端。美化檢視把 AI 的回覆排成 Markdown，標題、清單、表格和連結都照格式顯示，程式碼區塊會上色，並附「複製」按鈕。連結只接受 http(s)，會用外部瀏覽器開啟；圖片改成連結，不會自動載入。終端機畫面一直留在原處，不會被重繪或清除，切回終端時跟原本一模一樣。',
        'en-US': 'Formatted view: a CLI pane’s header has a new Terminal / Formatted toggle, set to Terminal by default. The formatted view renders the agent’s replies as Markdown, with headings, lists, tables and links laid out, and code blocks highlighted with a Copy button. Only http(s) links are kept, and they open in your browser; images become links and load nothing. The terminal stays where it is and is never redrawn or cleared, so switching back to Terminal shows it exactly as it was.',
        'ja-JP': '整形表示：CLI ペインのヘッダーに「ターミナル／整形」の切り替えが加わりました（既定はターミナル）。整形表示ではエージェントの返答を Markdown として表示し、見出し、リスト、表、リンクを整えて並べ、コードブロックは色分けして「コピー」ボタンを付けます。リンクは http(s) のものだけを残し、外部のブラウザーで開きます。画像はリンクに置き換え、読み込みません。ターミナルはそのまま残り、再描画も消去もされないので、ターミナルに戻すと元の表示のままです。',
        'zh-CN': '美化视图：CLI 分格的标题栏多了“终端｜美化”切换，默认是终端。美化视图把 AI 的回复排成 Markdown，标题、列表、表格和链接都按格式显示，代码块会高亮，并附“复制”按钮。链接只接受 http(s)，会用外部浏览器打开；图片改为链接，不会自动加载。终端画面一直保留在原处，不会被重绘或清除，切回终端时与原来一模一样。',
        'ko-KR': '서식 보기: CLI pane 머리글에 터미널 / 서식 전환이 생겼고 기본값은 터미널입니다. 서식 보기는 에이전트의 답변을 Markdown으로 보여 주며, 제목, 목록, 표, 링크를 형식대로 표시하고 코드 블록은 강조 표시와 함께 복사 버튼을 붙입니다. 링크는 http(s)만 남기고 외부 브라우저에서 열며, 이미지는 링크로 바뀌고 불러오지 않습니다. 터미널은 그대로 남아 다시 그리거나 지우지 않으므로, 터미널로 돌아가면 원래 모습 그대로입니다.',
        'es-ES': 'Vista formateada: la cabecera de un pane de CLI tiene un nuevo selector Terminal / Formateada, en Terminal por defecto. La vista formateada muestra las respuestas del agente como Markdown, con encabezados, listas, tablas y enlaces maquetados, y bloques de código resaltados con un botón Copiar. Solo se conservan los enlaces http(s), que se abren en tu navegador; las imágenes se convierten en enlaces y no cargan nada. La terminal se queda donde está y nunca se redibuja ni se borra, así que al volver a Terminal se ve exactamente como estaba.',
        'fr-FR': 'Vue mise en forme — l’en-tête d’un pane de CLI a un nouveau sélecteur Terminal / Mise en forme, sur Terminal par défaut. La vue mise en forme affiche les réponses de l’agent en Markdown, avec titres, listes, tableaux et liens mis en page, et des blocs de code colorés avec un bouton Copier. Seuls les liens http(s) sont conservés, et ils s’ouvrent dans votre navigateur ; les images deviennent des liens et ne chargent rien. Le terminal reste en place et n’est jamais redessiné ni effacé, si bien que revenir au Terminal le montre exactement tel qu’il était.',
        'de-DE': 'Formatierte Ansicht: Die Kopfzeile eines CLI-Bereichs hat einen neuen Umschalter Terminal / Formatiert, standardmäßig auf Terminal. Die formatierte Ansicht zeigt die Antworten des Agenten als Markdown, mit gesetzten Überschriften, Listen, Tabellen und Links sowie hervorgehobenen Codeblöcken mit einer Kopieren-Schaltfläche. Nur http(s)-Links bleiben erhalten und öffnen sich in Ihrem Browser; Bilder werden zu Links und laden nichts. Das Terminal bleibt, wo es ist, und wird nie neu gezeichnet oder geleert, sodass es nach dem Zurückschalten auf Terminal genau so aussieht wie vorher.',
        'pt-BR': 'Visualização formatada: o cabeçalho de um pane de CLI tem um novo seletor Terminal / Formatada, em Terminal por padrão. A visualização formatada mostra as respostas do agente como Markdown, com títulos, listas, tabelas e links diagramados, e blocos de código destacados com um botão Copiar. Só os links http(s) são mantidos, e eles abrem no seu navegador; imagens viram links e não carregam nada. O terminal fica onde está e nunca é redesenhado nem limpo, então voltar para Terminal o mostra exatamente como estava.',
        'ru-RU': 'Оформленный вид: в заголовке панели CLI появился переключатель «Терминал / Оформленный», по умолчанию — «Терминал». Оформленный вид показывает ответы агента как Markdown: заголовки, списки, таблицы и ссылки свёрстаны, а блоки кода подсвечены и снабжены кнопкой «Копировать». Остаются только ссылки http(s), и они открываются в вашем браузере; изображения превращаются в ссылки и ничего не загружают. Терминал остаётся на месте и никогда не перерисовывается и не очищается, поэтому после возврата на «Терминал» он выглядит точно так же, как раньше.',
        'vi-VN': 'Chế độ định dạng: thanh tiêu đề của pane CLI có thêm nút chuyển Terminal / Định dạng, mặc định là Terminal. Chế độ định dạng hiển thị câu trả lời của agent dưới dạng Markdown, với tiêu đề, danh sách, bảng và liên kết được trình bày đúng, còn khối mã được tô màu và có nút Sao chép. Chỉ giữ liên kết http(s), và chúng mở trong trình duyệt của bạn; hình ảnh được đổi thành liên kết và không tải gì. Terminal vẫn nằm nguyên chỗ cũ, không bao giờ bị vẽ lại hay xóa, nên khi chuyển về Terminal sẽ thấy đúng như trước.',
      },
      {
        'zh-TW': 'Claude 週額度：Claude 的週額度橫幅（例如「resets Nov 28 at 9pm」）現在認得出來，分格會亮額度燈，也會觸發自動切換帳號，不再被當成閒置、讓排隊的訊息一路堆到上限。',
        'en-US': 'Claude weekly limit: Claude’s weekly limit banner (such as “resets Nov 28 at 9pm”) is now recognised, so the pane shows its quota light and automatic account switching kicks in, instead of the pane reading idle while its queue fills to the cap.',
        'ja-JP': 'Claude の週間上限：Claude の週間上限のバナー（例：「resets Nov 28 at 9pm」）を認識するようになり、ペインの使用量ランプが点き、アカウントの自動切り替えも動きます。アイドル扱いのままキューが上限まで溜まることはなくなりました。',
        'zh-CN': 'Claude 周额度：Claude 的周额度横幅（例如“resets Nov 28 at 9pm”）现在能识别出来，分格会亮额度灯，也会触发自动切换账号，不再被当成空闲、让排队的消息一直堆到上限。',
        'ko-KR': 'Claude 주간 한도: Claude의 주간 한도 배너(예: “resets Nov 28 at 9pm”)를 이제 알아보므로, pane에 한도 표시등이 켜지고 계정 자동 전환도 작동합니다. pane이 유휴 상태로 보이면서 대기열이 상한까지 차는 일이 없어졌습니다.',
        'es-ES': 'Límite semanal de Claude: el aviso del límite semanal de Claude (como «resets Nov 28 at 9pm») ahora se reconoce, así que el pane enciende su indicador de cuota y entra en juego el cambio automático de cuenta, en lugar de parecer inactivo mientras su cola se llena hasta el tope.',
        'fr-FR': 'Limite hebdomadaire de Claude — le bandeau de limite hebdomadaire de Claude (comme « resets Nov 28 at 9pm ») est désormais reconnu ; le pane allume son voyant de quota et le changement automatique de compte se déclenche, au lieu de paraître inactif pendant que sa file se remplit jusqu’au plafond.',
        'de-DE': 'Claude-Wochenlimit: Das Wochenlimit-Banner von Claude (etwa „resets Nov 28 at 9pm“) wird jetzt erkannt, sodass der Bereich seine Kontingentanzeige aufleuchten lässt und der automatische Kontowechsel greift, statt untätig zu wirken, während sich seine Warteschlange bis zur Grenze füllt.',
        'pt-BR': 'Limite semanal do Claude: o aviso de limite semanal do Claude (como “resets Nov 28 at 9pm”) agora é reconhecido, então o pane acende o indicador de cota e a troca automática de conta entra em ação, em vez de parecer ocioso enquanto a fila dele enche até o limite.',
        'ru-RU': 'Недельный лимит Claude: баннер недельного лимита Claude (например, «resets Nov 28 at 9pm») теперь распознаётся, поэтому у панели загорается индикатор квоты и срабатывает автоматическое переключение аккаунта, а не так, что панель выглядит простаивающей, пока её очередь заполняется до предела.',
        'vi-VN': 'Hạn mức tuần của Claude: biểu ngữ hạn mức tuần của Claude (ví dụ “resets Nov 28 at 9pm”) giờ đã được nhận ra, nên pane bật đèn hạn mức và việc tự động chuyển tài khoản được kích hoạt, thay vì pane trông như đang rảnh trong khi hàng đợi đầy dần tới giới hạn.',
      },
      {
        'zh-TW': 'Telegram 訊息不再遺失：Telegram 等聊天室傳來的訊息遇到分格排隊滿時，改放進候補佇列，不會丟掉；排隊滿的通知多了［切換帳號並送出］和［查看分格］兩個按鈕，「重送」改名為「排回佇列」；分格被按下 STOP 時，通知會附［繼續］。Telegram token 被拒後每 10 分鐘自動重查一次，恢復後自動接回，「設定 → 聊天室」會顯示下次檢查時間和恢復時間。',
        'en-US': 'Telegram delivery: a message from Telegram or another chat that finds the pane’s queue full now waits in an overflow queue instead of being dropped. The queue-full notice offers [Switch account and send] and [Show pane], and Resend is renamed Requeue; when a pane was stopped with STOP, the notice adds [Resume]. When Telegram rejects the token, Navide checks it again every 10 minutes and reconnects once it is accepted, and Settings → Channels shows the next check and the recovery time.',
        'ja-JP': 'Telegram のメッセージが消えなくなりました：Telegram などのチャットから届いたメッセージは、ペインのキューがいっぱいでも捨てずに予備キューで待たせます。キューがいっぱいの通知には［アカウントを切り替えて送信］と［ペインを表示］の 2 つのボタンが付き、「再送」は「キューに戻す」に名前が変わりました。ペインが STOP で止められたときは、通知に［再開］が付きます。Telegram がトークンを拒否したあとは 10 分ごとに自動で確認し直し、受け付けられれば自動で再接続します。「設定 → チャット連携」に次の確認時刻と復旧時刻が表示されます。',
        'zh-CN': 'Telegram 消息不再丢失：Telegram 等聊天室传来的消息遇到分格排队满时，改放进候补队列，不会丢掉；排队满的通知多了［切换账号并发送］和［查看分格］两个按钮，“重发”改名为“排回队列”；分格被按下 STOP 时，通知会附［继续］。Telegram token 被拒后每 10 分钟自动重查一次，恢复后自动接回，“设置 → 聊天室”会显示下次检查时间和恢复时间。',
        'ko-KR': 'Telegram 메시지가 사라지지 않습니다: Telegram 같은 채팅에서 온 메시지는 pane 대기열이 가득 차도 버리지 않고 예비 대기열에서 기다립니다. 대기열이 가득 찼다는 알림에는 [계정 전환 후 보내기]와 [pane 보기] 두 버튼이 붙고, 다시 보내기는 대기열로 되돌리기로 이름이 바뀌었습니다. pane이 STOP으로 멈췄을 때는 알림에 [계속]이 붙습니다. Telegram이 토큰을 거부하면 10분마다 자동으로 다시 확인하고, 받아들여지면 자동으로 다시 연결하며, 설정 → 채널에 다음 확인 시각과 복구 시각이 표시됩니다.',
        'es-ES': 'Entrega de Telegram: un mensaje de Telegram u otro chat que encuentra llena la cola del pane ahora espera en una cola de reserva en lugar de perderse. El aviso de cola llena ofrece [Cambiar de cuenta y enviar] y [Ver pane], y Reenviar pasa a llamarse Volver a la cola; cuando un pane se detuvo con STOP, el aviso añade [Continuar]. Si Telegram rechaza el token, Navide lo vuelve a comprobar cada 10 minutos y se reconecta en cuanto lo acepta, y Ajustes → Channels muestra la próxima comprobación y la hora de recuperación.',
        'fr-FR': 'Livraison Telegram — un message de Telegram ou d’un autre chat qui trouve la file du pane pleine attend désormais dans une file de réserve au lieu d’être perdu. L’avis de file pleine propose [Changer de compte et envoyer] et [Afficher le pane], et Renvoyer devient Remettre en file ; quand un pane a été arrêté avec STOP, l’avis ajoute [Reprendre]. Quand Telegram refuse le jeton, Navide le revérifie toutes les 10 minutes et se reconnecte dès qu’il est accepté, et Réglages → Canaux affiche la prochaine vérification et l’heure du rétablissement.',
        'de-DE': 'Telegram-Zustellung: Eine Nachricht aus Telegram oder einem anderen Chat, die die Warteschlange des Bereichs voll vorfindet, wartet jetzt in einer Reserve-Warteschlange, statt verloren zu gehen. Der Hinweis zur vollen Warteschlange bietet [Konto wechseln und senden] und [Bereich anzeigen], und Erneut senden heißt jetzt Wieder einreihen; wurde ein Bereich mit STOP angehalten, ergänzt der Hinweis [Fortsetzen]. Lehnt Telegram das Token ab, prüft Navide es alle 10 Minuten erneut und verbindet sich wieder, sobald es angenommen wird, und Einstellungen → Kanäle zeigt die nächste Prüfung und die Wiederherstellungszeit.',
        'pt-BR': 'Entrega do Telegram: uma mensagem do Telegram ou de outro chat que encontra a fila do pane cheia agora espera em uma fila reserva em vez de ser perdida. O aviso de fila cheia oferece [Trocar de conta e enviar] e [Ver pane], e Reenviar passa a se chamar Voltar à fila; quando um pane foi parado com STOP, o aviso inclui [Continuar]. Quando o Telegram recusa o token, o Navide verifica de novo a cada 10 minutos e reconecta assim que ele é aceito, e Configurações → Canais mostra a próxima verificação e a hora da recuperação.',
        'ru-RU': 'Доставка Telegram: сообщение из Telegram или другого чата, заставшее очередь панели заполненной, теперь ждёт в резервной очереди, а не теряется. В уведомлении о полной очереди есть кнопки [Сменить аккаунт и отправить] и [Показать панель], а «Отправить снова» переименована в «Вернуть в очередь»; если панель остановили кнопкой STOP, в уведомлении появляется [Продолжить]. Если Telegram отклонил токен, Navide проверяет его снова каждые 10 минут и переподключается, как только токен принят, а в разделе «Настройки → Каналы» видно время следующей проверки и время восстановления.',
        'vi-VN': 'Gửi tin Telegram: tin nhắn từ Telegram hoặc kênh trò chuyện khác gặp lúc hàng đợi của pane đã đầy giờ sẽ chờ trong hàng đợi dự phòng thay vì bị bỏ. Thông báo hàng đợi đầy có hai nút [Đổi tài khoản và gửi] và [Xem pane], còn Gửi lại được đổi tên thành Xếp lại hàng; khi pane bị dừng bằng STOP, thông báo có thêm [Tiếp tục]. Khi Telegram từ chối token, Navide tự kiểm tra lại mỗi 10 phút và kết nối lại ngay khi token được chấp nhận, và Cài đặt → Kênh hiển thị lần kiểm tra kế tiếp cùng thời điểm khôi phục.',
      },
      {
        'zh-TW': 'Telegram 修正：綁定 Telegram 等聊天頻道時，每次送出請求前查系統代理設定的動作改在獨立的執行緒進行，macOS 高負載時後端不再因此停頓；代理的判斷和優先順序都不變。',
        'en-US': 'Telegram fix: with Telegram or another chat channel connected, the system proxy settings read before each request now run on a thread of their own, so the backend no longer stalls on them under heavy load on macOS; the proxy decision and its priority are unchanged.',
        'ja-JP': 'Telegram の修正：Telegram などのチャットチャネルを接続しているとき、リクエストのたびに行うシステムのプロキシ設定の読み取りを専用のスレッドで行うようにしたので、macOS の高負荷時にこれでバックエンドが止まることはなくなりました。プロキシの判定と優先順位は変わりません。',
        'zh-CN': 'Telegram 修正：绑定 Telegram 等聊天频道时，每次发送请求前读取系统代理设置的操作改在独立的线程进行，macOS 高负载时后端不再因此停顿；代理的判断和优先顺序都不变。',
        'ko-KR': 'Telegram 수정: Telegram 같은 채팅 채널을 연결해 두었을 때 요청마다 시스템 프록시 설정을 읽는 작업을 별도 스레드에서 하므로, macOS에서 부하가 높을 때 이 때문에 백엔드가 멈추지 않습니다. 프록시 판단과 우선순위는 그대로입니다.',
        'es-ES': 'Corrección de Telegram: con Telegram u otro canal de chat conectado, la lectura de la configuración de proxy del sistema antes de cada solicitud ahora se hace en un hilo propio, así que el backend ya no se bloquea por ella con carga alta en macOS; la decisión del proxy y su prioridad no cambian.',
        'fr-FR': 'Correction de Telegram — avec Telegram ou un autre canal de discussion connecté, la lecture des réglages de proxy du système avant chaque requête se fait désormais sur un fil à part, si bien que le backend ne se bloque plus dessus sous forte charge sur macOS ; le choix du proxy et sa priorité ne changent pas.',
        'de-DE': 'Telegram-Korrektur: Ist Telegram oder ein anderer Chat-Kanal verbunden, läuft das Lesen der System-Proxy-Einstellungen vor jeder Anfrage jetzt in einem eigenen Thread, sodass das Backend unter hoher Last auf macOS nicht mehr daran hängen bleibt; die Proxy-Entscheidung und ihre Priorität bleiben gleich.',
        'pt-BR': 'Correção do Telegram: com o Telegram ou outro canal de chat conectado, a leitura das configurações de proxy do sistema antes de cada solicitação agora roda em uma thread própria, então o backend não trava mais por causa dela sob carga alta no macOS; a decisão do proxy e a prioridade dela não mudam.',
        'ru-RU': 'Исправление Telegram: когда подключён Telegram или другой канал чата, чтение системных настроек прокси перед каждым запросом теперь выполняется в отдельном потоке, поэтому под высокой нагрузкой в macOS бэкенд больше на нём не зависает; выбор прокси и его приоритет не меняются.',
        'vi-VN': 'Sửa lỗi Telegram: khi đã kết nối Telegram hoặc kênh trò chuyện khác, việc đọc cài đặt proxy của hệ thống trước mỗi yêu cầu giờ chạy trên một luồng riêng, nên backend không còn bị đứng vì nó khi tải cao trên macOS; cách chọn proxy và thứ tự ưu tiên không đổi.',
      },
      {
        'zh-TW': '隱私說明更新：寫明檢查更新先連 dl.navide.dev，連不上才改連 GitHub Releases；登入 Navide Cloud 時，伺服器會看到這台電腦的主機名稱，用來當作裝置名稱。',
        'en-US': 'Privacy page update: update checks now go to dl.navide.dev first and to GitHub Releases only when the mirror cannot be reached, and signing in to Navide Cloud shares this machine’s host name, used as its device name.',
        'ja-JP': 'プライバシーの説明を更新：更新の確認はまず dl.navide.dev に接続し、つながらないときだけ GitHub Releases に接続すること、Navide Cloud へのサインインではこのマシンのホスト名がデバイス名としてサーバーに渡ることを明記しました。',
        'zh-CN': '隐私说明更新：写明检查更新先连接 dl.navide.dev，连不上才改连 GitHub Releases；登录 Navide Cloud 时，服务器会看到这台电脑的主机名，用作设备名称。',
        'ko-KR': '개인정보 안내 업데이트: 업데이트 확인은 먼저 dl.navide.dev에 연결하고 연결되지 않을 때만 GitHub Releases에 연결한다는 점, Navide Cloud에 로그인하면 이 컴퓨터의 호스트 이름이 기기 이름으로 서버에 전달된다는 점을 적었습니다.',
        'es-ES': 'Actualización de la página de privacidad: las comprobaciones de actualizaciones van primero a dl.navide.dev y a GitHub Releases solo cuando no se puede llegar al espejo, e iniciar sesión en Navide Cloud comparte el nombre de host de este equipo, que se usa como nombre del dispositivo.',
        'fr-FR': 'Mise à jour de la page de confidentialité — les vérifications de mise à jour passent d’abord par dl.navide.dev, et par GitHub Releases seulement quand le miroir est injoignable, et la connexion à Navide Cloud transmet le nom d’hôte de cette machine, utilisé comme nom d’appareil.',
        'de-DE': 'Aktualisierte Datenschutzseite: Update-Prüfungen gehen zuerst an dl.navide.dev und nur dann an GitHub Releases, wenn der Spiegel nicht erreichbar ist, und die Anmeldung bei Navide Cloud übermittelt den Hostnamen dieses Rechners als Gerätenamen.',
        'pt-BR': 'Página de privacidade atualizada: as verificações de atualização vão primeiro para dl.navide.dev e para o GitHub Releases só quando o espelho não responde, e entrar no Navide Cloud envia o nome de host desta máquina, usado como nome do dispositivo.',
        'ru-RU': 'Обновлена страница о конфиденциальности: проверка обновлений сначала обращается к dl.navide.dev и к GitHub Releases, только если зеркало недоступно, а при входе в Navide Cloud передаётся имя хоста этого компьютера, которое используется как имя устройства.',
        'vi-VN': 'Cập nhật trang quyền riêng tư: kiểm tra cập nhật giờ kết nối dl.navide.dev trước và chỉ chuyển sang GitHub Releases khi không kết nối được máy chủ phản chiếu, còn khi đăng nhập Navide Cloud, tên máy chủ của máy này được gửi đi để làm tên thiết bị.',
      },
      {
        'zh-TW': '已知限制：美化檢視只顯示這個視窗開啟後的對話；Kiro、Devin、SSH 和遠端分格不支援，切換按鈕會停用並說明原因；單則回覆超過 10 萬字會截斷，完整內容請切回終端。',
        'en-US': 'Known limitations: the formatted view shows only turns since the window opened; Kiro, Devin, SSH and remote panes are not supported, and their toggle is disabled with the reason; a reply over 100,000 characters is cut, so switch back to Terminal for the full text.',
        'ja-JP': '既知の制限：整形表示に出るのは、このウィンドウを開いてからの会話だけです。Kiro、Devin、SSH、リモートのペインには対応しておらず、切り替えは理由を添えて無効になります。10 万文字を超える返答は途中で省略されるので、全文はターミナルに戻して確認してください。',
        'zh-CN': '已知限制：美化视图只显示这个窗口打开后的对话；Kiro、Devin、SSH 和远程分格不支持，切换按钮会停用并说明原因；单条回复超过 10 万字会截断，完整内容请切回终端。',
        'ko-KR': '알려진 제한: 서식 보기에는 이 창을 연 뒤의 대화만 나옵니다. Kiro, Devin, SSH, 원격 pane은 지원하지 않으며 전환 버튼은 이유와 함께 비활성화됩니다. 10만 자가 넘는 답변은 잘리므로 전체 내용은 터미널로 돌아가서 보세요.',
        'es-ES': 'Limitaciones conocidas: la vista formateada solo muestra los turnos desde que se abrió la ventana; los panes de Kiro, Devin, SSH y remotos no son compatibles, y su selector aparece desactivado con el motivo; una respuesta de más de 100.000 caracteres se recorta, así que vuelve a Terminal para ver el texto completo.',
        'fr-FR': 'Limitations connues — la vue mise en forme ne montre que les échanges depuis l’ouverture de la fenêtre ; les panes Kiro, Devin, SSH et distants ne sont pas pris en charge, et leur sélecteur est désactivé avec la raison ; une réponse de plus de 100 000 caractères est coupée, alors revenez au Terminal pour le texte complet.',
        'de-DE': 'Bekannte Einschränkungen: Die formatierte Ansicht zeigt nur die Runden seit dem Öffnen des Fensters; Kiro-, Devin-, SSH- und Remote-Bereiche werden nicht unterstützt, ihr Umschalter ist mit Begründung deaktiviert; eine Antwort über 100.000 Zeichen wird gekürzt, den vollständigen Text sehen Sie nach dem Zurückschalten auf Terminal.',
        'pt-BR': 'Limitações conhecidas: a visualização formatada mostra só as interações desde que a janela foi aberta; panes do Kiro, Devin, SSH e remotos não são compatíveis, e o seletor deles fica desativado com o motivo; uma resposta com mais de 100.000 caracteres é cortada, então volte para Terminal para ver o texto completo.',
        'ru-RU': 'Известные ограничения: оформленный вид показывает только ходы с момента открытия окна; панели Kiro, Devin, SSH и удалённые не поддерживаются, и их переключатель отключён с указанием причины; ответ длиннее 100 000 символов обрезается, поэтому полный текст смотрите, вернувшись на «Терминал».',
        'vi-VN': 'Hạn chế đã biết: chế độ định dạng chỉ hiển thị các lượt kể từ khi mở cửa sổ; pane Kiro, Devin, SSH và từ xa chưa được hỗ trợ, nút chuyển của chúng bị tắt kèm lý do; câu trả lời dài hơn 100.000 ký tự sẽ bị cắt, nên hãy chuyển về Terminal để xem toàn văn.',
      },
    ],
  },
  {
    version: '0.2.49',
    title: {
      'zh-TW': 'MCP 健康燈號與自動復原，另有 SSH Remote 在 tmux 裡執行（實驗功能）、Kiro CLI 選模型與 Guard、外掛最小範本',
      'en-US': 'MCP Health Light and Self-Repair, Plus SSH Remote in tmux (Experimental), Kiro CLI Models and Guard, and a Minimal Plugin Template',
      'ja-JP': 'MCP のヘルスランプと自動復旧、SSH Remote の tmux 実行（実験的な機能）、Kiro CLI のモデル選択と Guard、最小のプラグインテンプレートも',
      'zh-CN': 'MCP 健康灯号与自动恢复，另有 SSH Remote 在 tmux 里运行（实验功能）、Kiro CLI 选择模型与 Guard、插件最小模板',
      'ko-KR': 'MCP 상태 표시등과 자동 복구, SSH Remote의 tmux 실행(실험 기능), Kiro CLI 모델 선택과 Guard, 최소 플러그인 템플릿',
      'es-ES': 'Luz de salud de MCP y autorreparación, además de SSH Remote en tmux (experimental), modelos y Guard para Kiro CLI y una plantilla mínima de complemento',
      'fr-FR': 'Voyant de santé MCP et réparation automatique, avec SSH Remote dans tmux (expérimental), modèles et Guard pour Kiro CLI et un modèle minimal de plugin',
      'de-DE': 'MCP-Statuslampe und Selbstreparatur, dazu SSH Remote in tmux (experimentell), Modelle und Guard für Kiro CLI und eine minimale Plug-in-Vorlage',
      'pt-BR': 'Luz de saúde do MCP e autorreparo, além de SSH Remote no tmux (experimental), modelos e Guard no Kiro CLI e um modelo mínimo de plug-in',
      'ru-RU': 'Индикатор состояния MCP и самовосстановление, а также SSH Remote в tmux (экспериментально), модели и Guard для Kiro CLI и минимальный шаблон плагина',
      'vi-VN': 'Đèn tình trạng MCP và tự khôi phục, kèm SSH Remote chạy trong tmux (thử nghiệm), chọn mô hình và Guard cho Kiro CLI, cùng mẫu plugin tối giản',
    },
    highlights: [
      {
        'zh-TW': 'MCP 健康檢查：Navide 每 5 分鐘檢查一次自己的工具伺服器（MCP），檢查失敗時改成每 30 秒一次。狀態列 Backend 旁多了 MCP 燈號：連續失敗一兩次變黃、三次變紅。變紅時 Navide 只重啟 MCP 監聽、沿用同一個 port，分格、CLI 和終端機都繼續執行；90 秒後仍是紅燈，主 bot 的私聊會收到一則通知。Backend 彈出視窗多了「重新啟動 MCP（不影響分格）」，紅燈時另有「重啟整個後端…」，會先列出這個視窗裡會被中斷的分格，請你確認後才執行。',
        'en-US': 'MCP health: Navide now checks its own tool server (MCP) every five minutes, and every 30 seconds while a check fails. An MCP light next to Backend in the status bar turns yellow after one or two failed checks in a row and red after three. On red, Navide restarts only the MCP listener, on the same port, so panes, CLIs and terminals keep running; if the light is still red 90 seconds later, the main bot’s direct chat gets one notice. The Backend popover gains Restart MCP, and, while the light is red, Restart the whole backend, which first lists the panes in this window it would interrupt and asks you to confirm.',
        'ja-JP': 'MCP のヘルスチェック：Navide が自分のツールサーバー（MCP）を 5 分ごとに確認し、確認に失敗している間は 30 秒ごとに確認します。ステータスバーの Backend の横に MCP ランプが加わり、続けて 1～2 回失敗すると黄、3 回で赤になります。赤になると Navide は MCP のリスナーだけを同じポートで再起動するので、ペイン、CLI、ターミナルはそのまま動き続けます。90 秒後もまだ赤なら、メイン bot の個別チャットに通知が 1 通届きます。Backend のポップオーバーに「MCP を再起動（ペインは継続）」が加わり、赤の間は「バックエンド全体を再起動…」も表示されます。こちらは中断されるこのウィンドウのペインを先に一覧にし、確認してから実行します。',
        'zh-CN': 'MCP 健康检查：Navide 每 5 分钟检查一次自己的工具服务器（MCP），检查失败时改为每 30 秒一次。状态栏 Backend 旁多了 MCP 灯号：连续失败一两次变黄、三次变红。变红时 Navide 只重启 MCP 监听、沿用同一个端口，分格、CLI 和终端都继续运行；90 秒后仍是红灯，主 bot 的私聊会收到一条通知。Backend 弹出窗口多了“重启 MCP（不影响分格）”，红灯时另有“重启整个后端…”，会先列出这个窗口里会被中断的分格，请你确认后才执行。',
        'ko-KR': 'MCP 상태 점검: Navide가 자체 도구 서버(MCP)를 5분마다 점검하고, 점검이 실패하는 동안에는 30초마다 점검합니다. 상태 표시줄의 Backend 옆에 MCP 표시등이 생겼고, 연속으로 한두 번 실패하면 노란색, 세 번이면 빨간색이 됩니다. 빨간색이 되면 Navide는 MCP 리스너만 같은 포트로 다시 시작하므로 pane, CLI, 터미널은 계속 실행됩니다. 90초 뒤에도 빨간색이면 메인 bot의 개인 채팅으로 알림이 한 번 갑니다. Backend 팝오버에 MCP 다시 시작(창은 계속 실행)이 추가되었고, 빨간색인 동안에는 백엔드 전체 다시 시작도 나타납니다. 이 버튼은 중단될 이 창의 pane을 먼저 보여 주고 확인을 받은 뒤 실행합니다.',
        'es-ES': 'Salud de MCP: Navide comprueba su propio servidor de herramientas (MCP) cada cinco minutos, y cada 30 segundos mientras una comprobación falla. Una luz MCP junto a Backend en la barra de estado se pone amarilla tras uno o dos fallos seguidos y roja tras tres. En rojo, Navide reinicia solo el listener de MCP, en el mismo puerto, así que los panes, las CLI y los terminales siguen funcionando; si la luz sigue en rojo 90 segundos después, el chat directo del bot principal recibe un aviso. El menú de Backend suma Reiniciar MCP y, mientras la luz está en rojo, Reiniciar todo el backend, que antes enumera los panes de esta ventana que interrumpiría y te pide confirmación.',
        'fr-FR': 'Santé MCP — Navide vérifie désormais son propre serveur d’outils (MCP) toutes les cinq minutes, et toutes les 30 secondes tant qu’une vérification échoue. Un voyant MCP à côté de Backend dans la barre d’état passe au jaune après un ou deux échecs d’affilée et au rouge après trois. Au rouge, Navide redémarre seulement l’écouteur MCP, sur le même port, si bien que les panes, les CLI et les terminaux continuent de tourner ; si le voyant est encore rouge 90 secondes plus tard, la discussion directe du bot principal reçoit une notification. Le menu de Backend gagne Redémarrer MCP et, tant que le voyant est rouge, Redémarrer tout le backend, qui liste d’abord les panes de cette fenêtre qu’il interromprait et vous demande de confirmer.',
        'de-DE': 'MCP-Zustand: Navide prüft seinen eigenen Werkzeugserver (MCP) jetzt alle fünf Minuten und alle 30 Sekunden, solange eine Prüfung fehlschlägt. Eine MCP-Lampe neben Backend in der Statusleiste wird nach ein oder zwei Fehlschlägen in Folge gelb und nach drei rot. Bei Rot startet Navide nur den MCP-Listener neu, auf demselben Port, sodass Bereiche, CLIs und Terminals weiterlaufen; ist die Lampe 90 Sekunden später noch rot, erhält der Direktchat des Haupt-Bots einen Hinweis. Das Backend-Popover erhält MCP neu starten und, solange die Lampe rot ist, Ganzes Backend neu starten, das zuerst die Bereiche dieses Fensters auflistet, die es unterbrechen würde, und um Bestätigung bittet.',
        'pt-BR': 'Saúde do MCP: o Navide agora verifica o próprio servidor de ferramentas (MCP) a cada cinco minutos, e a cada 30 segundos enquanto uma verificação falha. Uma luz MCP ao lado de Backend na barra de status fica amarela após uma ou duas falhas seguidas e vermelha após três. No vermelho, o Navide reinicia só o listener do MCP, na mesma porta, então panes, CLIs e terminais continuam rodando; se a luz ainda estiver vermelha 90 segundos depois, o chat direto do bot principal recebe um aviso. O menu de Backend ganha Reiniciar o MCP e, enquanto a luz está vermelha, Reiniciar o backend inteiro, que antes lista os panes desta janela que seriam interrompidos e pede sua confirmação.',
        'ru-RU': 'Состояние MCP: Navide теперь проверяет собственный сервер инструментов (MCP) каждые пять минут, а пока проверка не проходит — каждые 30 секунд. Рядом с Backend в строке состояния появился индикатор MCP: после одной-двух неудачных проверок подряд он желтеет, после трёх — краснеет. При красном Navide перезапускает только слушатель MCP на том же порту, поэтому панели, CLI и терминалы продолжают работать; если через 90 секунд индикатор всё ещё красный, в личный чат главного бота приходит одно уведомление. Во всплывающем окне Backend появились «Перезапустить MCP» и, пока индикатор красный, «Перезапустить весь бэкенд»: он сначала показывает панели этого окна, которые будут прерваны, и просит подтверждения.',
        'vi-VN': 'Tình trạng MCP: Navide giờ kiểm tra máy chủ công cụ của chính mình (MCP) mỗi năm phút, và mỗi 30 giây khi lần kiểm tra thất bại. Thanh trạng thái có thêm đèn MCP cạnh Backend: chuyển vàng sau một hai lần thất bại liên tiếp và đỏ sau ba lần. Khi đỏ, Navide chỉ khởi động lại bộ lắng nghe MCP trên cùng cổng, nên các pane, CLI và terminal vẫn chạy; nếu 90 giây sau đèn vẫn đỏ, cuộc trò chuyện riêng của bot chính nhận một thông báo. Cửa sổ Backend có thêm Khởi động lại MCP và, khi đèn đỏ, Khởi động lại toàn bộ backend, nút này liệt kê trước các pane trong cửa sổ sẽ bị gián đoạn và hỏi bạn xác nhận.',
      },
      {
        'zh-TW': '分格失去 Navide 工具時：自動重新連線會等後端恢復後才試，分格接回後會發一則通知到綁定它的聊天。高負載下後端比較不會卡住：資源面板的輪詢不再在事件迴圈上計算每個分格的連線風險，分格對話紀錄改在獨立的執行緒寫入。cli_open_agent 看不到任務送達時改回 kickoff: "unverified"，不再回 "failed"；重送前請先用 cli_get_status 確認。',
        'en-US': 'Panes that lost Navide’s tools: an automatic reconnect now waits until the backend has recovered, and a pane that comes back sends one notice to the chats bound to it. The backend stalls less under heavy load: the resource panel’s poll no longer works out every pane’s connection risk on the event loop, and pane logs are written on a thread of their own. cli_open_agent answers kickoff: "unverified" instead of "failed" when it could not see the task arrive, so read cli_get_status before resending.',
        'ja-JP': 'Navide のツールを失ったペイン：自動の再接続はバックエンドが回復するまで待ってから行い、戻ったペインはそれに紐づくチャットに通知を 1 通送ります。高負荷時にバックエンドが止まりにくくなりました。リソースパネルのポーリングがイベントループ上で全ペインの接続リスクを計算しなくなり、ペインの会話ログは専用のスレッドで書き込みます。cli_open_agent はタスクの到着を確認できなかったとき "failed" ではなく kickoff: "unverified" を返します。再送の前に cli_get_status で確かめてください。',
        'zh-CN': '分格失去 Navide 工具时：自动重新连接会等后端恢复后才尝试，分格接回后会发一条通知到绑定它的聊天。高负载下后端更不容易卡住：资源面板的轮询不再在事件循环上计算每个分格的连接风险，分格对话记录改在独立的线程写入。cli_open_agent 看不到任务送达时改为返回 kickoff: "unverified"，不再返回 "failed"；重发前请先用 cli_get_status 确认。',
        'ko-KR': 'Navide 도구를 잃은 pane: 자동 재연결은 백엔드가 회복될 때까지 기다린 뒤 시도하고, 돌아온 pane은 연결된 채팅으로 알림을 한 번 보냅니다. 부하가 높을 때 백엔드가 덜 멈춥니다. 리소스 패널의 폴링이 더 이상 이벤트 루프에서 모든 pane의 연결 위험을 계산하지 않고, pane 대화 기록은 별도 스레드에서 씁니다. cli_open_agent는 작업 도착을 확인하지 못하면 "failed" 대신 kickoff: "unverified"를 돌려주므로, 다시 보내기 전에 cli_get_status를 확인하세요.',
        'es-ES': 'Panes que perdieron las herramientas de Navide: la reconexión automática ahora espera a que el backend se recupere, y un pane que vuelve envía un aviso a los chats vinculados a él. El backend se bloquea menos con carga alta: el sondeo del panel de recursos ya no calcula el riesgo de conexión de cada pane en el bucle de eventos, y los registros de los panes se escriben en un hilo propio. cli_open_agent responde kickoff: "unverified" en lugar de "failed" cuando no pudo ver llegar la tarea, así que consulta cli_get_status antes de reenviarla.',
        'fr-FR': 'Panes qui ont perdu les outils de Navide — la reconnexion automatique attend désormais que le backend soit rétabli, et un pane qui revient envoie une notification aux discussions qui lui sont liées. Le backend se bloque moins sous forte charge : le sondage du panneau des ressources ne calcule plus le risque de connexion de chaque pane sur la boucle d’événements, et les journaux des panes sont écrits sur un fil à part. cli_open_agent répond kickoff: "unverified" au lieu de "failed" quand il n’a pas vu la tâche arriver, alors consultez cli_get_status avant de la renvoyer.',
        'de-DE': 'Bereiche, die die Navide-Werkzeuge verloren haben: Eine automatische Wiederverbindung wartet jetzt, bis sich das Backend erholt hat, und ein zurückgekehrter Bereich sendet einen Hinweis an die mit ihm verknüpften Chats. Unter hoher Last stockt das Backend seltener: Die Abfrage des Ressourcenbereichs berechnet das Verbindungsrisiko der Bereiche nicht mehr auf der Ereignisschleife, und die Protokolle der Bereiche werden in einem eigenen Thread geschrieben. cli_open_agent antwortet kickoff: "unverified" statt "failed", wenn es die Ankunft der Aufgabe nicht sehen konnte; prüfen Sie vor einem erneuten Senden cli_get_status.',
        'pt-BR': 'Panes que perderam as ferramentas do Navide: a reconexão automática agora espera o backend se recuperar, e um pane que volta envia um aviso aos chats vinculados a ele. O backend trava menos sob carga alta: a consulta do painel de recursos não calcula mais o risco de conexão de cada pane no loop de eventos, e os registros dos panes são gravados em uma thread própria. O cli_open_agent responde kickoff: "unverified" em vez de "failed" quando não conseguiu ver a tarefa chegar, então consulte o cli_get_status antes de reenviar.',
        'ru-RU': 'Панели, потерявшие инструменты Navide: автоматическое переподключение теперь ждёт, пока бэкенд восстановится, а вернувшаяся панель отправляет одно уведомление в привязанные к ней чаты. Под высокой нагрузкой бэкенд реже зависает: опрос панели ресурсов больше не вычисляет риск подключения каждой панели в цикле событий, а журналы панелей пишутся в отдельном потоке. Если cli_open_agent не увидел, что задача дошла, он отвечает kickoff: "unverified" вместо "failed"; перед повторной отправкой проверьте cli_get_status.',
        'vi-VN': 'Pane mất công cụ của Navide: việc tự kết nối lại giờ chờ backend hồi phục rồi mới thử, và pane quay lại sẽ gửi một thông báo đến các cuộc trò chuyện gắn với nó. Backend ít bị đứng hơn khi tải cao: lượt kiểm tra của bảng tài nguyên không còn tính rủi ro kết nối của mọi pane trên vòng lặp sự kiện, và nhật ký pane được ghi trên một luồng riêng. Khi không thấy tác vụ đến nơi, cli_open_agent trả về kickoff: "unverified" thay vì "failed", nên hãy xem cli_get_status trước khi gửi lại.',
      },
      {
        'zh-TW': 'SSH Remote 在 tmux 裡執行（實驗功能，預設關閉）：SSH Remote 對話框多了「在主機的 tmux 裡執行」勾選框。勾選且主機有 tmux 時，分格會在主機上用自己的 tmux session 執行，連線中斷時 CLI 或 shell 繼續跑，重新連線或 Navide 重開後會接回同一個 session；關閉分格就結束該 session。Navide 使用自己的 tmux server（tmux -L navide），不動你自己的 session 和設定。不勾選時分格和 0.2.48 完全一樣。CLI 下方的說明也改成重新連線時「會試著接回」原本的對話，不再保證接得回。',
        'en-US': 'SSH Remote in tmux (experimental, off by default): the SSH Remote dialog has a new Run in tmux on the host box. Ticked, and when the host has tmux, the pane runs in a tmux session of its own there, so the CLI or shell keeps running while the connection is down, and a reconnect or a Navide restart attaches to that same session. Closing the pane ends its session. Navide uses a tmux server of its own (tmux -L navide), so your own sessions and settings are untouched. Left off, a pane is exactly the 0.2.48 one. The note under a CLI now says a reconnect tries to resume its conversation, instead of promising it will.',
        'ja-JP': 'SSH Remote を tmux で実行（実験的な機能、既定はオフ）：SSH Remote のダイアログに「ホストの tmux で実行する」チェックボックスが加わりました。オンにしてホストに tmux があれば、ペインはホスト上の専用の tmux セッションで動くので、接続が切れても CLI やシェルは動き続け、再接続や Navide の再起動のあとは同じセッションに戻ります。ペインを閉じるとそのセッションも終了します。Navide は専用の tmux サーバー（tmux -L navide）を使うので、自分の tmux セッションや設定には触れません。オフのままなら、ペインは 0.2.48 とまったく同じです。CLI の下の説明も、再接続時に会話へ「戻ろうとする」という表現に変わり、必ず戻れるとは書かなくなりました。',
        'zh-CN': 'SSH Remote 在 tmux 里运行（实验功能，默认关闭）：SSH Remote 对话框多了“在主机的 tmux 里运行”复选框。勾选且主机有 tmux 时，分格会在主机上用自己的 tmux session 运行，连接中断时 CLI 或 shell 继续运行，重新连接或 Navide 重启后会接回同一个 session；关闭分格就结束该 session。Navide 使用自己的 tmux server（tmux -L navide），不改动你自己的 session 和设置。不勾选时分格与 0.2.48 完全一样。CLI 下方的说明也改为重新连接时“会尝试接回”原来的对话，不再保证接得回。',
        'ko-KR': 'tmux에서 SSH Remote 실행(실험 기능, 기본값 꺼짐): SSH Remote 대화 상자에 호스트의 tmux에서 실행 체크박스가 생겼습니다. 체크하고 호스트에 tmux가 있으면 pane은 호스트의 전용 tmux 세션에서 실행되므로 연결이 끊겨도 CLI나 셸은 계속 실행되고, 다시 연결하거나 Navide를 다시 시작하면 같은 세션에 다시 붙습니다. pane을 닫으면 그 세션도 끝납니다. Navide는 전용 tmux 서버(tmux -L navide)를 쓰므로 사용자의 tmux 세션과 설정은 건드리지 않습니다. 체크하지 않으면 pane은 0.2.48과 완전히 같습니다. CLI 아래 설명도 다시 연결할 때 대화를 이어 가려고 시도한다고 바뀌었고, 반드시 이어진다고 약속하지 않습니다.',
        'es-ES': 'SSH Remote en tmux (experimental, desactivado por defecto): el diálogo de SSH Remote tiene una nueva casilla, Ejecutar en tmux en el host. Marcada, y si el host tiene tmux, el pane se ejecuta allí en una sesión de tmux propia, de modo que la CLI o el shell siguen funcionando mientras la conexión está caída, y una reconexión o un reinicio de Navide se vuelve a conectar a esa misma sesión. Cerrar el pane termina su sesión. Navide usa un servidor de tmux propio (tmux -L navide), así que tus sesiones y ajustes no se tocan. Sin marcar, el pane es exactamente el de 0.2.48. La nota bajo una CLI ahora dice que una reconexión intenta retomar su conversación, en lugar de prometerlo.',
        'fr-FR': 'SSH Remote dans tmux (expérimental, désactivé par défaut) — la boîte de dialogue de SSH Remote a une nouvelle case, Exécuter dans tmux sur l’hôte. Cochée, et si l’hôte a tmux, le pane tourne là-bas dans une session tmux à lui, si bien que la CLI ou le shell continue de tourner pendant la coupure, et une reconnexion ou un redémarrage de Navide se rattache à cette même session. Fermer le pane met fin à sa session. Navide utilise son propre serveur tmux (tmux -L navide), donc vos sessions et réglages restent intacts. Décochée, le pane est exactement celui de 0.2.48. La note sous une CLI dit désormais qu’une reconnexion tente de reprendre sa conversation, au lieu de le promettre.',
        'de-DE': 'SSH Remote in tmux (experimentell, standardmäßig aus): Der SSH-Remote-Dialog hat ein neues Kästchen, Auf dem Host in tmux ausführen. Ist es angekreuzt und hat der Host tmux, läuft der Bereich dort in einer eigenen tmux-Sitzung, sodass CLI oder Shell weiterlaufen, während die Verbindung unterbrochen ist, und eine erneute Verbindung oder ein Neustart von Navide sich wieder an dieselbe Sitzung hängt. Das Schließen des Bereichs beendet seine Sitzung. Navide verwendet einen eigenen tmux-Server (tmux -L navide), Ihre eigenen Sitzungen und Einstellungen bleiben also unberührt. Ohne Häkchen ist ein Bereich genau der aus 0.2.48. Der Hinweis unter einer CLI sagt jetzt, dass eine erneute Verbindung versucht, das Gespräch fortzusetzen, statt es zu versprechen.',
        'pt-BR': 'SSH Remote no tmux (experimental, desligado por padrão): o diálogo do SSH Remote tem uma nova caixa, Executar no tmux do host. Marcada, e quando o host tem tmux, o pane roda lá em uma sessão de tmux própria, então a CLI ou o shell continuam rodando enquanto a conexão está caída, e uma reconexão ou um reinício do Navide se reconecta à mesma sessão. Fechar o pane encerra a sessão. O Navide usa um servidor de tmux próprio (tmux -L navide), então suas sessões e configurações não são tocadas. Desmarcada, o pane é exatamente o de 0.2.48. A nota abaixo de uma CLI agora diz que uma reconexão tenta retomar a conversa, em vez de prometer isso.',
        'ru-RU': 'SSH Remote в tmux (экспериментально, по умолчанию выключено): в диалоге SSH Remote появился флажок «Запускать в tmux на хосте». Если он включён и на хосте есть tmux, панель работает там в собственной сессии tmux, поэтому CLI или оболочка продолжают работать, пока соединение разорвано, а переподключение или перезапуск Navide подключается к той же сессии. Закрытие панели завершает её сессию. Navide использует собственный сервер tmux (tmux -L navide), так что ваши сессии и настройки не затрагиваются. Без флажка панель точно такая же, как в 0.2.48. Подсказка под CLI теперь говорит, что переподключение пытается продолжить разговор, а не обещает это.',
        'vi-VN': 'SSH Remote chạy trong tmux (thử nghiệm, mặc định tắt): hộp thoại SSH Remote có thêm ô Chạy trong tmux trên máy chủ. Khi đánh dấu và máy chủ có tmux, pane chạy trong một phiên tmux riêng ở đó, nên CLI hoặc shell vẫn chạy khi mất kết nối, và khi kết nối lại hoặc Navide khởi động lại sẽ gắn lại vào đúng phiên đó. Đóng pane sẽ kết thúc phiên của nó. Navide dùng máy chủ tmux riêng (tmux -L navide), nên các phiên và thiết lập tmux của bạn không bị đụng tới. Không đánh dấu thì pane giống hệt bản 0.2.48. Ghi chú dưới CLI giờ nói rằng khi kết nối lại sẽ cố tiếp tục cuộc trò chuyện, thay vì hứa chắc chắn.',
      },
      {
        'zh-TW': 'Kiro CLI：開 kiro 分格時可以選模型和 effort（新分格對話框、設定、cli_open_agent 都可以），Navide 會以 --model 和 --effort 帶給它。在 macOS 和 Linux 上，Navide Guard 透過分格自己 Kiro home 裡的 PreToolUse hook 看得到 Kiro 的工具呼叫，符合 Guard 規則的呼叫會被拒絕、並把原因交給 Kiro。不會寫入你 ~/.kiro 的 hook。',
        'en-US': 'Kiro CLI: pick a model and effort when opening a kiro pane, in the new pane dialog, Settings or cli_open_agent, and Navide passes them as --model and --effort. On macOS and Linux, Navide Guard now sees a Kiro pane’s tool calls through a PreToolUse hook in the pane’s own Kiro home, and refuses a call a Guard rule matches, with the reason handed to Kiro. Your ~/.kiro hooks are not written.',
        'ja-JP': 'Kiro CLI：kiro のペインを開くときにモデルと effort を選べるようになりました（新しいペインのダイアログ、設定、cli_open_agent のどれでも）。Navide はそれを --model と --effort として渡します。macOS と Linux では、ペイン専用の Kiro ホームに置く PreToolUse フックを通じて Navide Guard が Kiro のツール呼び出しを確認でき、Guard のルールに当たる呼び出しは理由を添えて拒否します。~/.kiro のフックには書き込みません。',
        'zh-CN': 'Kiro CLI：打开 kiro 分格时可以选择模型和 effort（新分格对话框、设置、cli_open_agent 都可以），Navide 会以 --model 和 --effort 传给它。在 macOS 和 Linux 上，Navide Guard 通过分格自己 Kiro home 里的 PreToolUse hook 看得到 Kiro 的工具调用，符合 Guard 规则的调用会被拒绝，并把原因交给 Kiro。不会写入你 ~/.kiro 的 hook。',
        'ko-KR': 'Kiro CLI: kiro pane을 열 때 모델과 effort를 고를 수 있습니다(새 pane 대화 상자, 설정, cli_open_agent 모두 가능). Navide는 이를 --model과 --effort로 넘깁니다. macOS와 Linux에서는 pane 전용 Kiro 홈의 PreToolUse 훅을 통해 Navide Guard가 Kiro의 도구 호출을 보고, Guard 규칙에 걸리는 호출은 이유와 함께 거부합니다. ~/.kiro의 훅에는 쓰지 않습니다.',
        'es-ES': 'Kiro CLI: elige modelo y esfuerzo al abrir un pane de kiro, en el diálogo de nuevo pane, en Ajustes o con cli_open_agent, y Navide los pasa como --model y --effort. En macOS y Linux, Navide Guard ve ahora las llamadas a herramientas de un pane de Kiro mediante un hook PreToolUse en el propio directorio de Kiro del pane, y rechaza una llamada que coincide con una regla de Guard, entregando el motivo a Kiro. Tus hooks de ~/.kiro no se modifican.',
        'fr-FR': 'Kiro CLI — choisissez un modèle et un effort en ouvrant un pane kiro, dans la boîte de dialogue de nouveau pane, les Réglages ou cli_open_agent, et Navide les transmet comme --model et --effort. Sur macOS et Linux, Navide Guard voit désormais les appels d’outils d’un pane Kiro grâce à un hook PreToolUse dans le dossier Kiro propre au pane, et refuse un appel qui correspond à une règle Guard, en transmettant la raison à Kiro. Vos hooks de ~/.kiro ne sont pas modifiés.',
        'de-DE': 'Kiro CLI: Wählen Sie beim Öffnen eines kiro-Bereichs Modell und Effort, im Dialog für neue Bereiche, in den Einstellungen oder über cli_open_agent, und Navide übergibt sie als --model und --effort. Unter macOS und Linux sieht Navide Guard jetzt die Werkzeugaufrufe eines Kiro-Bereichs über einen PreToolUse-Hook im eigenen Kiro-Verzeichnis des Bereichs und lehnt einen Aufruf ab, auf den eine Guard-Regel zutrifft, mit der Begründung an Kiro. Ihre Hooks in ~/.kiro werden nicht geschrieben.',
        'pt-BR': 'Kiro CLI: escolha modelo e esforço ao abrir um pane do kiro, no diálogo de novo pane, nas Configurações ou pelo cli_open_agent, e o Navide os passa como --model e --effort. No macOS e no Linux, o Navide Guard agora vê as chamadas de ferramentas de um pane do Kiro por meio de um hook PreToolUse na pasta do Kiro do próprio pane, e recusa uma chamada que corresponde a uma regra do Guard, entregando o motivo ao Kiro. Seus hooks em ~/.kiro não são alterados.',
        'ru-RU': 'Kiro CLI: при открытии панели kiro можно выбрать модель и effort — в диалоге новой панели, в настройках или через cli_open_agent, — и Navide передаёт их как --model и --effort. В macOS и Linux Navide Guard теперь видит вызовы инструментов панели Kiro через хук PreToolUse в собственном каталоге Kiro этой панели и отклоняет вызов, подпадающий под правило Guard, передавая причину Kiro. Ваши хуки в ~/.kiro не изменяются.',
        'vi-VN': 'Kiro CLI: chọn mô hình và effort khi mở pane kiro, trong hộp thoại pane mới, Cài đặt hoặc cli_open_agent, và Navide truyền chúng dưới dạng --model và --effort. Trên macOS và Linux, Navide Guard giờ thấy được các lệnh gọi công cụ của pane Kiro qua hook PreToolUse trong thư mục Kiro riêng của pane, và từ chối lệnh gọi khớp với quy tắc Guard, kèm lý do gửi cho Kiro. Các hook trong ~/.kiro của bạn không bị ghi đè.',
      },
      {
        'zh-TW': 'Navide 外掛開發者：examples/hello-plugin 是最小的 Navide 外掛，直接複製就能用（一個畫面、不用建置、不要權限），Build for Navide 也多了「從零到上架」一節，從空資料夾到審核通過的每個指令依序列出。「設定 → Navide 市集 → 開發者」多了兩個指令的複製按鈕和「開啟範本」。公開套件改為 plugin-packages-1.0.2，navide-plugin init 寫出的範本現在附 package.json，在外掛資料夾執行 npm install && npm run check && npm run package 即可，不會跑去 npm 找同名套件。',
        'en-US': 'For Navide plugin developers: examples/hello-plugin is the smallest Navide plugin, ready to copy (one view, no build step, no permissions), and Build for Navide has a new section, From zero to a listing, with every command in order from an empty folder to a reviewed version. Settings → Navide Marketplace → Developer gains Copy buttons for its two commands and Open Template. The packages are now plugin-packages-1.0.2, whose navide-plugin init writes a package.json, so npm install && npm run check && npm run package works in the plugin’s folder without looking anything up on npm.',
        'ja-JP': 'Navide プラグインの開発者向け：examples/hello-plugin はコピーしてすぐ使える最小の Navide プラグインです（画面 1 つ、ビルド不要、権限なし）。Build for Navide には、空のフォルダーから審査済みのバージョンまでの全コマンドを順に並べた新しい節「ゼロから掲載まで」が加わりました。「設定 → Navide マーケットプレイス → 開発者」には 2 つのコマンドのコピーボタンと「テンプレートを開く」が加わりました。公開パッケージは plugin-packages-1.0.2 になり、navide-plugin init が package.json も書き出すので、プラグインのフォルダーで npm install && npm run check && npm run package を実行すれば済み、npm で同名のパッケージを探しに行くことはありません。',
        'zh-CN': 'Navide 插件开发者：examples/hello-plugin 是最小的 Navide 插件，直接复制就能用（一个界面、无需构建、不要权限），Build for Navide 也多了“从零到上架”一节，从空文件夹到审核通过的每条命令依次列出。“设置 → Navide 市场 → 开发者”多了两条命令的复制按钮和“打开模板”。公开包改为 plugin-packages-1.0.2，navide-plugin init 写出的模板现在附带 package.json，在插件文件夹执行 npm install && npm run check && npm run package 即可，不会去 npm 查找同名包。',
        'ko-KR': 'Navide 플러그인 개발자: examples/hello-plugin은 복사해서 바로 쓸 수 있는 가장 작은 Navide 플러그인입니다(화면 하나, 빌드 없음, 권한 없음). Build for Navide에는 빈 폴더에서 심사를 마친 버전까지 모든 명령을 순서대로 담은 새 절, 처음부터 게시까지가 추가되었습니다. 설정 → Navide 마켓플레이스 → 개발자에 두 명령의 복사 버튼과 템플릿 열기가 생겼습니다. 공개 패키지는 plugin-packages-1.0.2가 되었고 navide-plugin init이 package.json도 만들어 주므로, 플러그인 폴더에서 npm install && npm run check && npm run package만 실행하면 되며 npm에서 같은 이름의 패키지를 찾지 않습니다.',
        'es-ES': 'Para quienes desarrollan complementos de Navide: examples/hello-plugin es el complemento de Navide más pequeño, listo para copiar (una vista, sin compilación, sin permisos), y Build for Navide tiene una nueva sección, De cero a una publicación, con todos los comandos en orden desde una carpeta vacía hasta una versión revisada. Ajustes → Navide Marketplace → Desarrollador suma botones Copiar para sus dos comandos y Abrir plantilla. Los paquetes son ahora plugin-packages-1.0.2, cuyo navide-plugin init escribe un package.json, así que npm install && npm run check && npm run package funciona en la carpeta del complemento sin buscar nada en npm.',
        'fr-FR': 'Pour les développeurs de plugins Navide — examples/hello-plugin est le plus petit plugin Navide, prêt à copier (une vue, sans compilation, sans permissions), et Build for Navide a une nouvelle section, De zéro à une publication, avec chaque commande dans l’ordre, d’un dossier vide à une version examinée. Réglages → Navide Marketplace → Développeur gagne des boutons Copier pour ses deux commandes et Ouvrir le modèle. Les paquets sont désormais plugin-packages-1.0.2, dont navide-plugin init écrit un package.json, si bien que npm install && npm run check && npm run package fonctionne dans le dossier du plugin sans rien chercher sur npm.',
        'de-DE': 'Für Navide-Plug-in-Entwickler: examples/hello-plugin ist das kleinste Navide-Plug-in, bereit zum Kopieren (eine Ansicht, kein Build-Schritt, keine Berechtigungen), und Build for Navide hat einen neuen Abschnitt, Von null bis zum Eintrag, mit allen Befehlen in Reihenfolge vom leeren Ordner bis zur geprüften Version. Einstellungen → Navide Marketplace → Entwickler erhält Kopieren-Schaltflächen für die beiden Befehle und Vorlage öffnen. Die Pakete sind jetzt plugin-packages-1.0.2, dessen navide-plugin init eine package.json schreibt, sodass npm install && npm run check && npm run package im Ordner des Plug-ins funktioniert, ohne etwas auf npm nachzuschlagen.',
        'pt-BR': 'Para quem desenvolve plug-ins do Navide: examples/hello-plugin é o menor plug-in do Navide, pronto para copiar (uma visualização, sem etapa de build, sem permissões), e o Build for Navide tem uma nova seção, Do zero à publicação, com todos os comandos em ordem, de uma pasta vazia até uma versão revisada. Configurações → Navide Marketplace → Desenvolvedor ganha botões Copiar para seus dois comandos e Abrir modelo. Os pacotes agora são plugin-packages-1.0.2, cujo navide-plugin init grava um package.json, então npm install && npm run check && npm run package funciona na pasta do plug-in sem procurar nada no npm.',
        'ru-RU': 'Для разработчиков плагинов Navide: examples/hello-plugin — самый маленький плагин Navide, готовый к копированию (одно представление, без сборки, без разрешений), а в Build for Navide появился раздел «С нуля до публикации» со всеми командами по порядку — от пустой папки до проверенной версии. В «Настройки → Navide Marketplace → Разработчик» появились кнопки копирования двух команд и «Открыть шаблон». Пакеты теперь plugin-packages-1.0.2, и navide-plugin init записывает package.json, поэтому в папке плагина работает npm install && npm run check && npm run package, ничего не ища в npm.',
        'vi-VN': 'Cho nhà phát triển plugin Navide: examples/hello-plugin là plugin Navide nhỏ nhất, sao chép là dùng được (một màn hình, không cần build, không cần quyền), và Build for Navide có thêm phần Từ con số không đến khi lên kệ, liệt kê theo thứ tự mọi lệnh từ thư mục trống đến phiên bản đã được duyệt. Cài đặt → Navide Marketplace → Nhà phát triển có thêm nút Sao chép cho hai lệnh và Mở mẫu. Gói giờ là plugin-packages-1.0.2, với navide-plugin init ghi thêm package.json, nên chỉ cần chạy npm install && npm run check && npm run package trong thư mục plugin mà không phải tra cứu gì trên npm.',
      },
      {
        'zh-TW': '隱私修正：程序命令列裡認得出來的 API key 或 token，連線風險檢查在寫入前會先遮罩，舊版寫入的紀錄在升級時遮罩一次，風險判斷不變。刪除用瀏覽器登入的帳號時，現在會真的刪掉它的資料夾，不再只是改名留在磁碟上；Windows 上因為檔案被開著而刪不掉的部分，會在下次刪除或下次啟動時移除。',
        'en-US': 'Privacy fixes: API keys and tokens that are recognized in a process’s command line are now masked before the connection-risk check stores them, rows written by earlier versions are masked once on upgrade, and risk decisions are unchanged. Deleting an account that signed in through a browser now removes its folder instead of only renaming it aside; anything Windows cannot remove because a file is open is removed on a later delete or the next launch.',
        'ja-JP': 'プライバシーの修正：プロセスのコマンドラインに含まれる API キーやトークンのうち、認識できたものは、接続リスクの確認が保存する前に伏せ字にし、以前のバージョンが書いた記録もアップグレード時に一度だけ伏せ字にします。リスクの判定は変わりません。ブラウザーでサインインしたアカウントを削除すると、フォルダーを名前を変えて残すのではなく実際に削除するようになりました。Windows でファイルが開いていて削除できなかった分は、次の削除か次回の起動時に削除します。',
        'zh-CN': '隐私修正：进程命令行里认得出来的 API key 或 token，连接风险检查在写入前会先遮蔽，旧版写入的记录在升级时遮蔽一次，风险判断不变。删除通过浏览器登录的账号时，现在会真正删除它的文件夹，不再只是改名留在磁盘上；Windows 上因为文件被打开而删不掉的部分，会在下次删除或下次启动时移除。',
        'ko-KR': '개인정보 수정: 프로세스 명령줄에 들어 있는 API 키나 토큰 중 알아볼 수 있는 것은 연결 위험 점검이 저장하기 전에 가려지고, 이전 버전이 기록한 행도 업그레이드할 때 한 번 가려집니다. 위험 판단은 바뀌지 않습니다. 브라우저로 로그인한 계정을 삭제하면 이제 폴더 이름만 바꿔 남기지 않고 실제로 지웁니다. Windows에서 파일이 열려 있어 지우지 못한 부분은 다음 삭제나 다음 실행 때 지워집니다.',
        'es-ES': 'Correcciones de privacidad: las claves de API y los tokens que se reconocen en la línea de comandos de un proceso ahora se enmascaran antes de que la comprobación de riesgo de conexión los guarde, las filas escritas por versiones anteriores se enmascaran una vez al actualizar y las decisiones de riesgo no cambian. Eliminar una cuenta que inició sesión desde el navegador ahora borra su carpeta en lugar de solo renombrarla y dejarla aparte; lo que Windows no puede borrar porque un archivo está abierto se borra en una eliminación posterior o en el siguiente inicio.',
        'fr-FR': 'Corrections de confidentialité — les clés d’API et les jetons reconnus sur la ligne de commande d’un processus sont désormais masqués avant que la vérification du risque de connexion ne les enregistre, les lignes écrites par les versions précédentes sont masquées une fois à la mise à jour, et les décisions de risque ne changent pas. Supprimer un compte connecté par le navigateur supprime désormais son dossier au lieu de seulement le renommer à côté ; ce que Windows ne peut pas supprimer parce qu’un fichier est ouvert l’est lors d’une suppression ultérieure ou du prochain lancement.',
        'de-DE': 'Datenschutzkorrekturen: API-Schlüssel und Tokens, die in der Befehlszeile eines Prozesses erkannt werden, werden jetzt maskiert, bevor die Prüfung des Verbindungsrisikos sie speichert; von früheren Versionen geschriebene Zeilen werden beim Update einmal maskiert, und die Risikoentscheidungen bleiben gleich. Das Löschen eines über den Browser angemeldeten Kontos entfernt jetzt seinen Ordner, statt ihn nur umzubenennen; was Windows wegen einer geöffneten Datei nicht entfernen kann, wird beim nächsten Löschen oder Start entfernt.',
        'pt-BR': 'Correções de privacidade: as chaves de API e os tokens reconhecidos na linha de comando de um processo agora são mascarados antes que a verificação de risco de conexão os grave, as linhas gravadas por versões anteriores são mascaradas uma vez na atualização e as decisões de risco não mudam. Excluir uma conta que fez login pelo navegador agora remove a pasta dela, em vez de só renomeá-la e deixá-la de lado; o que o Windows não consegue remover porque um arquivo está aberto é removido em uma exclusão posterior ou na próxima inicialização.',
        'ru-RU': 'Исправления конфиденциальности: распознанные ключи API и токены в командной строке процесса теперь маскируются до того, как проверка риска подключения их сохранит; записи, сделанные прежними версиями, маскируются один раз при обновлении, а решения о риске не меняются. Удаление аккаунта, вошедшего через браузер, теперь удаляет его папку, а не просто переименовывает её; то, что Windows не может удалить из-за открытого файла, удаляется при следующем удалении или запуске.',
        'vi-VN': 'Sửa lỗi quyền riêng tư: API key và token nhận ra được trên dòng lệnh của một tiến trình giờ được che trước khi bước kiểm tra rủi ro kết nối lưu lại, các dòng do phiên bản cũ ghi sẽ được che một lần khi nâng cấp, và kết quả đánh giá rủi ro không đổi. Xóa một tài khoản đăng nhập qua trình duyệt giờ xóa hẳn thư mục của nó thay vì chỉ đổi tên để lại; phần Windows không xóa được vì tệp đang mở sẽ được xóa ở lần xóa sau hoặc lần khởi động kế tiếp.',
      },
      {
        'zh-TW': '已知限制：Kiro 的模型、effort 與 Guard 是依 Kiro 文件實作、用模擬程式測試，還沒在真正的 kiro-cli 上驗證；Guard 遇到認不得的工具呼叫會放行，而且只在 macOS 和 Linux 有效；Kiro 分格仍不能接續對話，也沒有用量、登入與帳號切換。tmux 勾選框只用模擬的 ssh 和 tmux 測過，還沒在真正有 tmux 的主機上驗證；接回之後 CLI 繼續執行，但裡面的 Navide 工具會刻意失效，要結束 CLI、關掉分格再從對話框重開才會恢復，斷線期間的輸出也不會出現在捲動紀錄裡。Windows 上無法單獨重啟 MCP 監聽：紅燈會維持，要用「重啟整個後端…」恢復。',
        'en-US': 'Known limitations: Kiro’s model, effort and Guard were built from Kiro’s documentation and tested against a stand-in, not a real kiro-cli; Guard lets through a call it does not recognise and runs only on macOS and Linux, and Kiro panes still do not resume a conversation or show usage, sign-in or account switching. The tmux box has been tested only against a stand-in ssh and tmux, not yet on a real host; after a reattach the CLI keeps running but Navide’s tools in it stop working, on purpose, so exit the CLI and close and reopen the pane to get them back, and output printed while disconnected is not in the scrollback. On Windows the MCP listener cannot be restarted on its own: the light stays red and Restart the whole backend is the way back.',
        'ja-JP': '既知の制限：Kiro のモデル、effort、Guard は Kiro のドキュメントをもとに作り、代用のプログラムで確認したもので、本物の kiro-cli ではまだ検証していません。Guard は認識できないツール呼び出しを通し、macOS と Linux でしか動きません。Kiro のペインは引き続き会話の再開、使用量、サインイン、アカウント切り替えに対応していません。tmux のチェックボックスは代用の ssh と tmux でしか確認しておらず、実際のホストではまだ検証していません。再接続後も CLI は動き続けますが、その中の Navide のツールは意図的に使えなくなるので、CLI を終了してペインを閉じ、開き直すと戻ります。切断中に出た出力はスクロールバックに残りません。Windows では MCP のリスナーだけを再起動できず、ランプは赤のままになるので「バックエンド全体を再起動…」で復旧します。',
        'zh-CN': '已知限制：Kiro 的模型、effort 与 Guard 是依据 Kiro 文档实现、用模拟程序测试的，还没有在真正的 kiro-cli 上验证；Guard 遇到无法识别的工具调用会放行，而且只在 macOS 和 Linux 有效；Kiro 分格仍不能接续对话，也没有用量、登录与账号切换。tmux 复选框只用模拟的 ssh 和 tmux 测过，还没有在真正装有 tmux 的主机上验证；接回之后 CLI 继续运行，但其中的 Navide 工具会刻意失效，需要退出 CLI、关闭分格再从对话框重新打开才会恢复，断线期间的输出也不会出现在滚动记录里。Windows 上无法单独重启 MCP 监听：红灯会保持，需要用“重启整个后端…”恢复。',
        'ko-KR': '알려진 제한: Kiro의 모델, effort, Guard는 Kiro 문서를 바탕으로 만들고 대역 프로그램으로 시험했으며, 실제 kiro-cli에서는 아직 검증하지 않았습니다. Guard는 알아볼 수 없는 도구 호출을 통과시키고 macOS와 Linux에서만 동작하며, Kiro pane은 여전히 대화 이어 가기, 사용량, 로그인, 계정 전환을 지원하지 않습니다. tmux 체크박스는 대역 ssh와 tmux로만 시험했고 실제 호스트에서는 아직 검증하지 않았습니다. 다시 붙은 뒤에도 CLI는 계속 실행되지만 그 안의 Navide 도구는 의도적으로 동작하지 않으므로, CLI를 끝내고 pane을 닫았다가 다시 열어야 돌아옵니다. 연결이 끊긴 동안 출력된 내용은 스크롤백에 남지 않습니다. Windows에서는 MCP 리스너만 따로 다시 시작할 수 없어 표시등이 빨간색으로 남으며, 백엔드 전체 다시 시작으로 복구합니다.',
        'es-ES': 'Limitaciones conocidas: el modelo, el esfuerzo y Guard de Kiro se hicieron a partir de su documentación y se probaron con un sustituto, no con un kiro-cli real; Guard deja pasar una llamada que no reconoce y solo funciona en macOS y Linux, y los panes de Kiro siguen sin retomar conversaciones ni mostrar uso, inicio de sesión o cambio de cuenta. La casilla de tmux solo se ha probado con un ssh y un tmux sustitutos, aún no en un host real; tras reconectarse, la CLI sigue funcionando pero las herramientas de Navide en ella dejan de funcionar, a propósito, así que sal de la CLI y cierra y vuelve a abrir el pane para recuperarlas, y lo que se imprimió durante la desconexión no está en el historial. En Windows el listener de MCP no se puede reiniciar por separado: la luz sigue en rojo y Reiniciar todo el backend es la forma de recuperarlo.',
        'fr-FR': 'Limitations connues — le modèle, l’effort et Guard de Kiro ont été faits d’après sa documentation et testés avec un substitut, pas avec un vrai kiro-cli ; Guard laisse passer un appel qu’il ne reconnaît pas et ne fonctionne que sur macOS et Linux, et les panes Kiro ne reprennent toujours pas de conversation et n’affichent ni utilisation, ni connexion, ni changement de compte. La case tmux n’a été testée qu’avec un ssh et un tmux de substitution, pas encore sur un vrai hôte ; après un rattachement, la CLI continue de tourner mais les outils de Navide n’y fonctionnent plus, volontairement, alors quittez la CLI, fermez et rouvrez le pane pour les retrouver, et ce qui s’est affiché pendant la coupure n’est pas dans l’historique. Sous Windows, l’écouteur MCP ne peut pas être redémarré seul — le voyant reste rouge et Redémarrer tout le backend est le moyen de revenir.',
        'de-DE': 'Bekannte Einschränkungen: Modell, Effort und Guard für Kiro wurden nach der Kiro-Dokumentation gebaut und mit einem Stellvertreter getestet, nicht mit einem echten kiro-cli; Guard lässt einen Aufruf durch, den es nicht erkennt, und läuft nur unter macOS und Linux, und Kiro-Bereiche setzen weiterhin kein Gespräch fort und zeigen weder Nutzung noch Anmeldung oder Kontowechsel. Das tmux-Kästchen wurde nur mit stellvertretendem ssh und tmux getestet, noch nicht auf einem echten Host; nach dem Wiederanhängen läuft die CLI weiter, aber die Navide-Werkzeuge darin funktionieren absichtlich nicht mehr, also beenden Sie die CLI und schließen und öffnen Sie den Bereich neu, um sie zurückzubekommen, und Ausgaben während der Unterbrechung fehlen im Verlauf. Unter Windows lässt sich der MCP-Listener nicht allein neu starten: Die Lampe bleibt rot, und Ganzes Backend neu starten ist der Weg zurück.',
        'pt-BR': 'Limitações conhecidas: o modelo, o esforço e o Guard do Kiro foram feitos a partir da documentação do Kiro e testados com um substituto, não com um kiro-cli real; o Guard deixa passar uma chamada que não reconhece e só funciona no macOS e no Linux, e os panes do Kiro ainda não retomam conversas nem mostram uso, login ou troca de conta. A caixa do tmux só foi testada com ssh e tmux substitutos, ainda não em um host real; depois de reconectar, a CLI continua rodando, mas as ferramentas do Navide nela param de funcionar, de propósito, então saia da CLI e feche e reabra o pane para recuperá-las, e o que foi impresso durante a desconexão não fica no histórico. No Windows, o listener do MCP não pode ser reiniciado sozinho: a luz continua vermelha e Reiniciar o backend inteiro é o caminho de volta.',
        'ru-RU': 'Известные ограничения: модель, effort и Guard для Kiro сделаны по документации Kiro и проверены на заглушке, а не на настоящем kiro-cli; Guard пропускает вызов, который не распознаёт, и работает только в macOS и Linux, а панели Kiro по-прежнему не продолжают разговор и не показывают использование, вход и смену аккаунта. Флажок tmux проверен только на заглушках ssh и tmux, на настоящем хосте — ещё нет; после повторного подключения CLI продолжает работать, но инструменты Navide в нём намеренно перестают работать, поэтому выйдите из CLI, закройте и снова откройте панель, чтобы их вернуть, а вывод за время разрыва не попадает в историю прокрутки. В Windows слушатель MCP нельзя перезапустить отдельно: индикатор остаётся красным, и вернуть работу можно через «Перезапустить весь бэкенд».',
        'vi-VN': 'Hạn chế đã biết: mô hình, effort và Guard của Kiro được làm theo tài liệu của Kiro và thử với chương trình giả lập, chưa phải kiro-cli thật; Guard cho qua lệnh gọi nó không nhận ra và chỉ chạy trên macOS và Linux, còn pane Kiro vẫn chưa tiếp tục được cuộc trò chuyện và chưa hiện mức dùng, đăng nhập hay chuyển tài khoản. Ô tmux mới chỉ được thử với ssh và tmux giả lập, chưa trên máy chủ thật; sau khi gắn lại, CLI vẫn chạy nhưng công cụ Navide trong đó cố ý ngừng hoạt động, nên hãy thoát CLI rồi đóng và mở lại pane để có lại, và phần đầu ra in ra lúc mất kết nối không có trong lịch sử cuộn. Trên Windows không thể khởi động lại riêng bộ lắng nghe MCP: đèn vẫn đỏ và Khởi động lại toàn bộ backend là cách khôi phục.',
      },
    ],
  },
  {
    version: '0.2.48',
    title: {
      'zh-TW': '擬人模式：分格變成辦公室裡的小人，另有 SSH Remote 在遠端開 Claude、Codex（實驗功能）與 Telegram /status 分格明細',
      'en-US': 'Persona Mode: Your Panes as People in an Office, Plus Claude and Codex Over SSH Remote (Experimental) and Per-Pane /status Cards',
      'ja-JP': 'ペルソナモード：ペインがオフィスの人物に、SSH Remote でリモートの Claude・Codex（実験的な機能）、Telegram /status のペインごとの明細も',
      'zh-CN': '拟人模式：分格变成办公室里的小人，另有 SSH Remote 在远程打开 Claude、Codex（实验功能）与 Telegram /status 分格明细',
      'ko-KR': '페르소나 모드: pane이 사무실의 사람으로, SSH Remote에서 Claude·Codex 실행(실험 기능)과 Telegram /status pane별 카드도 추가',
      'es-ES': 'Modo Persona: tus panes como personas en una oficina, además de Claude y Codex por SSH Remote (experimental) y tarjetas por pane en /status',
      'fr-FR': 'Mode Persona : vos panes deviennent des personnes dans un bureau, avec Claude et Codex via SSH Remote (expérimental) et des cartes par pane dans /status',
      'de-DE': 'Persona-Modus: Ihre Bereiche als Personen im Büro, dazu Claude und Codex über SSH Remote (experimentell) und Karten pro Bereich in /status',
      'pt-BR': 'Modo Persona: seus panes como pessoas em um escritório, além de Claude e Codex pelo SSH Remote (experimental) e cartões por pane no /status',
      'ru-RU': 'Режим «Персонажи»: панели — люди в офисе, а также Claude и Codex через SSH Remote (экспериментально) и карточки панелей в /status',
      'vi-VN': 'Chế độ Nhân vật: mỗi pane là một người trong văn phòng, kèm Claude và Codex qua SSH Remote (thử nghiệm) và thẻ từng pane trong /status',
    },
    highlights: [
      {
        'zh-TW': '擬人模式：「排列模式」多了第 5 種「擬人」，把工作區畫成一間辦公室。每個分格是一個坐在桌前的小人，看動作就知道它在做什麼：打字是執行中、舉手是在等你回答、喝咖啡或打瞌睡是閒置、螢幕冒煙是出錯、電池見底是額度用完。房間就是你原本的分頁：照常切換分頁，辦公室就跟著換，門牌上寫著這間的人數與執行中、等待、出錯的數目。',
        'en-US': 'Persona mode: View mode gains a fifth choice, Persona, which draws the workspace as an office. Each pane is a person at a desk whose pose shows what it is doing: typing while running, a raised hand while waiting for your answer, coffee or dozing while idle, a smoking monitor on an error, an empty battery when out of quota. Rooms are your existing tabs: switch tabs as before and the office follows, with the room’s head count and how many are running, waiting or failing on its door plate.',
        'ja-JP': 'ペルソナモード：「表示モード」に 5 つ目の「ペルソナ」が加わり、ワークスペースをオフィスとして描きます。各ペインは机に向かう人物で、動作を見れば状態がわかります。タイピングは実行中、手を挙げているのは回答待ち、コーヒーや居眠りはアイドル、モニターから煙はエラー、空の電池は使用量切れです。部屋はこれまでのタブそのもので、いつもどおりタブを切り替えるとオフィスも切り替わり、ドアの表札に人数と実行中・回答待ち・エラーの数が表示されます。',
        'zh-CN': '拟人模式：“排列模式”多了第 5 种“拟人”，把工作区画成一间办公室。每个分格是一个坐在桌前的小人，看动作就知道它在做什么：打字是运行中、举手是在等你回答、喝咖啡或打瞌睡是空闲、屏幕冒烟是出错、电池见底是额度用完。房间就是你原来的标签页：照常切换标签页，办公室就跟着换，门牌上写着这间的人数与运行中、等待、出错的数目。',
        'ko-KR': '페르소나 모드: 보기 모드에 다섯 번째 페르소나가 추가되어 워크스페이스를 사무실로 그립니다. 각 pane은 책상에 앉은 사람이고 동작만 봐도 상태를 알 수 있습니다. 타이핑은 실행 중, 손을 든 것은 답을 기다리는 중, 커피나 졸음은 유휴, 연기 나는 모니터는 오류, 빈 배터리는 사용량 소진입니다. 방은 기존 탭 그대로이므로 평소처럼 탭을 바꾸면 사무실도 따라 바뀌고, 문패에 인원과 실행 중·대기·오류 수가 표시됩니다.',
        'es-ES': 'Modo Persona: el modo de vista suma una quinta opción, Persona, que dibuja el espacio de trabajo como una oficina. Cada pane es una persona en su escritorio y su postura muestra lo que hace: teclea mientras se ejecuta, levanta la mano mientras espera tu respuesta, toma café o dormita si está inactivo, su monitor echa humo ante un error y su batería se vacía al quedarse sin cuota. Las salas son tus pestañas de siempre: cambia de pestaña como antes y la oficina la sigue, con el número de personas y cuántas se ejecutan, esperan o fallan en el letrero de la puerta.',
        'fr-FR': 'Mode Persona — le mode d’affichage gagne un cinquième choix, Persona, qui dessine l’espace de travail comme un bureau. Chaque pane est une personne à son poste dont la posture montre ce qu’il fait : il tape pendant l’exécution, lève la main quand il attend votre réponse, boit un café ou somnole au repos, son écran fume en cas d’erreur et sa batterie se vide quand le quota est épuisé. Les pièces sont vos onglets habituels : changez d’onglet comme avant et le bureau suit, avec sur la plaque de la porte le nombre de personnes et combien sont en cours, en attente ou en erreur.',
        'de-DE': 'Persona-Modus: Die Ansicht erhält eine fünfte Wahl, Persona, die den Arbeitsbereich als Büro zeichnet. Jeder Bereich ist eine Person am Schreibtisch, deren Haltung zeigt, was er tut: Tippen bei laufender Arbeit, erhobene Hand beim Warten auf Ihre Antwort, Kaffee oder Dösen im Leerlauf, ein rauchender Monitor bei einem Fehler, eine leere Batterie bei aufgebrauchtem Kontingent. Die Räume sind Ihre bisherigen Tabs: Wechseln Sie Tabs wie gewohnt, und das Büro folgt; das Türschild nennt die Personenzahl und wie viele laufen, warten oder fehlschlagen.',
        'pt-BR': 'Modo Persona: o modo de visualização ganha uma quinta opção, Persona, que desenha o espaço de trabalho como um escritório. Cada pane é uma pessoa em uma mesa, e a postura mostra o que ele está fazendo: digitando enquanto roda, com a mão levantada esperando sua resposta, tomando café ou cochilando quando ocioso, com o monitor soltando fumaça em um erro e a bateria vazia quando a cota acaba. As salas são as suas abas de sempre: troque de aba como antes e o escritório acompanha, com o número de pessoas e quantas estão rodando, esperando ou com falha na placa da porta.',
        'ru-RU': 'Режим «Персонажи»: в режимах просмотра появился пятый — «Персонажи», который рисует рабочую область как офис. Каждая панель — человек за столом, и по его позе видно, что она делает: печатает, пока работает, поднимает руку, когда ждёт вашего ответа, пьёт кофе или дремлет в простое, монитор дымится при ошибке, а батарея пустеет, когда квота исчерпана. Комнаты — это ваши привычные вкладки: переключайте их как обычно, и офис следует за ними, а на табличке у двери видно число людей и сколько из них работают, ждут или с ошибкой.',
        'vi-VN': 'Chế độ Nhân vật: Chế độ xem có thêm lựa chọn thứ năm là Nhân vật, vẽ không gian làm việc thành một văn phòng. Mỗi pane là một người ngồi tại bàn, nhìn tư thế là biết pane đang làm gì: gõ phím khi đang chạy, giơ tay khi chờ bạn trả lời, uống cà phê hoặc ngủ gật khi rảnh, màn hình bốc khói khi lỗi, pin cạn khi hết hạn mức. Các phòng chính là các tab sẵn có: chuyển tab như trước và văn phòng chuyển theo, biển cửa ghi số người và số pane đang chạy, đang chờ hoặc đang lỗi.',
      },
      {
        'zh-TW': '大樓總覽與狀態卡：有兩個以上分頁時，右上角的大樓圖示會打開大樓總覽，一層樓一個房間，有分格在等待或出錯的樓層會亮燈，點樓層就切到那個分頁。點一下小人會出現狀態卡（狀態、持續多久、等著回答的問題，以及「聚焦這格」「回到格狀」），按兩下直接聚焦該分格。配色沿用現有的狀態色（含你自訂的）和群組色。',
        'en-US': 'Building overview and status cards: with two or more tabs, the building icon in the top right opens an overview with one floor per room, lit where a pane is waiting or failing; click a floor to go to that tab. Click a person for a status card (status, how long, the pending question, Focus this pane and Back to grid), or double-click to focus the pane. The colours are the ones you already know: the status colours, including your own, and the group colours.',
        'ja-JP': 'ビル全体と状態カード：タブが 2 つ以上あるときは、右上のビルのアイコンからビル全体を開けます。1 フロアが 1 部屋で、回答待ちやエラーのペインがあるフロアにはランプが灯り、フロアをクリックするとそのタブに切り替わります。人物をクリックすると状態カード（状態、経過時間、回答待ちの質問、「このペインにフォーカス」「グリッドに戻る」）が開き、ダブルクリックでそのペインにフォーカスします。配色はこれまでの状態色（自分で変えた色も含む）とグループ色をそのまま使います。',
        'zh-CN': '大楼总览与状态卡：有两个以上标签页时，右上角的大楼图标会打开大楼总览，一层楼一个房间，有分格在等待或出错的楼层会亮灯，点楼层就切到那个标签页。点一下小人会出现状态卡（状态、持续多久、等待回答的问题，以及“聚焦此格”“回到网格”），双击直接聚焦该分格。配色沿用现有的状态色（含你自定义的）和群组色。',
        'ko-KR': '건물 전체와 상태 카드: 탭이 두 개 이상이면 오른쪽 위의 건물 아이콘으로 건물 전체를 엽니다. 한 층이 한 방이고, 대기 중이거나 오류가 난 pane이 있는 층에는 불이 켜지며, 층을 누르면 그 탭으로 이동합니다. 사람을 누르면 상태 카드(상태, 지속 시간, 답을 기다리는 질문, 이 창에 포커스, 그리드로 돌아가기)가 열리고, 두 번 누르면 바로 그 pane에 포커스합니다. 색은 기존 상태 색(직접 바꾼 색 포함)과 그룹 색을 그대로 씁니다.',
        'es-ES': 'Vista del edificio y tarjetas de estado: con dos o más pestañas, el icono del edificio arriba a la derecha abre una vista con una planta por sala, iluminada donde un pane espera o falla; haz clic en una planta para ir a esa pestaña. Haz clic en una persona para ver su tarjeta de estado (estado, cuánto tiempo, la pregunta pendiente, Enfocar este panel y Volver a la cuadrícula), o doble clic para enfocar el pane. Los colores son los de siempre: los de estado, incluidos los tuyos, y los de grupo.',
        'fr-FR': 'Vue de l’immeuble et cartes d’état — avec deux onglets ou plus, l’icône d’immeuble en haut à droite ouvre une vue avec un étage par pièce, éclairé là où un pane attend ou échoue ; cliquez sur un étage pour aller à cet onglet. Cliquez sur une personne pour sa carte d’état (état, depuis combien de temps, la question en attente, Focus sur ce volet et Retour à la grille), ou double-cliquez pour donner le focus au pane. Les couleurs sont celles que vous connaissez déjà : les couleurs d’état, y compris les vôtres, et les couleurs de groupe.',
        'de-DE': 'Gebäudeübersicht und Statuskarten: Bei zwei oder mehr Tabs öffnet das Gebäudesymbol oben rechts eine Übersicht mit einem Stockwerk pro Raum, beleuchtet, wo ein Bereich wartet oder fehlschlägt; ein Klick auf ein Stockwerk wechselt zu diesem Tab. Ein Klick auf eine Person zeigt ihre Statuskarte (Status, wie lange, die offene Frage, Diesen Bereich fokussieren und Zurück zum Raster), ein Doppelklick fokussiert den Bereich. Die Farben sind die vertrauten: die Statusfarben, auch Ihre eigenen, und die Gruppenfarben.',
        'pt-BR': 'Visão do prédio e cartões de status: com duas ou mais abas, o ícone do prédio no canto superior direito abre uma visão com um andar por sala, aceso onde um pane está esperando ou com falha; clique em um andar para ir àquela aba. Clique em uma pessoa para ver o cartão de status (status, há quanto tempo, a pergunta pendente, Focar este painel e Voltar à grade), ou clique duas vezes para focar o pane. As cores são as que você já conhece: as de status, incluindo as suas, e as de grupo.',
        'ru-RU': 'Всё здание и карточки состояния: если вкладок две или больше, значок здания в правом верхнем углу открывает обзор, где каждый этаж — комната, а этаж, где панель ждёт или с ошибкой, освещён; щелчок по этажу переключает на эту вкладку. Щелчок по человеку открывает карточку состояния (состояние, как долго, вопрос, ждущий ответа, «Фокус на эту панель» и «Назад к сетке»), двойной щелчок сразу переходит к панели. Цвета привычные: цвета состояний, включая ваши, и цвета групп.',
        'vi-VN': 'Tổng quan toà nhà và thẻ trạng thái: khi có từ hai tab trở lên, biểu tượng toà nhà ở góc trên bên phải mở phần tổng quan, mỗi tầng là một phòng, tầng nào có pane đang chờ hoặc đang lỗi thì sáng đèn; bấm vào tầng để chuyển sang tab đó. Bấm vào một người để xem thẻ trạng thái (trạng thái, đã bao lâu, câu hỏi đang chờ, Tập trung vào ô này và Về dạng lưới), hoặc bấm đúp để tập trung vào pane đó. Màu sắc vẫn là những màu quen thuộc: màu trạng thái, kể cả màu bạn tự chỉnh, và màu nhóm.',
      },
      {
        'zh-TW': 'SSH Remote 可以開 CLI 了（實驗功能）：對話框多了遠端資料夾（預設 ~）和要開什麼：終端機，或 Claude、Codex 等支援的 CLI，在遠端主機上自己登入。Claude 和 Codex 透過 SSH 連線使用 Navide 工具，用的是只給這個分格、關閉就失效的工具 token。SSH 分格在 Navide 重開後會還原，等你點開才連線。重新連線或重開後，Navide 會試著用 Claude 或 Codex 自己的 session id 接回原本的對話，不會接到同資料夾的別的對話；接不上就開新對話並告訴你。這在已登入的主機上還沒實際驗證過，Codex 也要主機有 /proc 或 lsof 才找得到 session id。',
        'en-US': 'SSH Remote opens CLIs (experimental): the dialog takes a remote folder (~ by default) and what to open there: a terminal, or Claude, Codex or another supported CLI, signed in on the host itself. Claude and Codex use Navide’s tools through the SSH connection, with a tool token made for that pane only that stops working when it closes. SSH panes come back after Navide restarts and wait for you to open them. After a reconnect or restart, Navide tries to continue a Claude or Codex pane’s own conversation by its session id, never another one in the same folder, and starts a new one and says so when it can’t. This has not been verified on a signed-in host yet, and Codex’s session id is found only on hosts with /proc or lsof.',
        'ja-JP': 'SSH Remote で CLI を開けるように（実験的な機能）：ダイアログでリモートフォルダー（既定は ~）と、そこで開くもの（ターミナル、または Claude・Codex などの対応 CLI）を選べます。CLI はリモートホスト上で自分でサインインします。Claude と Codex は SSH 接続を通じて Navide のツールを使い、トークンはそのペイン専用で、閉じると無効になります。SSH のペインは Navide を再起動すると復元され、開くまで接続しません。再接続や再起動のあと、Navide は Claude や Codex のペインをセッション ID で自分の会話に戻そうとし、同じフォルダーの別の会話にはつながりません。戻せないときは新しい会話を始めてそう伝えます。サインイン済みのホストではまだ検証されておらず、Codex のセッション ID は /proc か lsof のあるホストでしか見つかりません。',
        'zh-CN': 'SSH Remote 可以打开 CLI 了（实验功能）：对话框多了远程文件夹（默认 ~）和要打开什么：终端，或 Claude、Codex 等支持的 CLI，在远程主机上自行登录。Claude 和 Codex 通过 SSH 连接使用 Navide 工具，用的是只给这个分格、关闭就失效的工具 token。SSH 分格在 Navide 重启后会还原，等你点开才连接。重新连接或重启后，Navide 会尝试用 Claude 或 Codex 自己的 session id 接回原来的对话，不会接到同一文件夹的其他对话；接不上就开新对话并告诉你。这在已登录的主机上还没实际验证过，Codex 也需要主机有 /proc 或 lsof 才找得到 session id。',
        'ko-KR': 'SSH Remote에서 CLI 실행(실험 기능): 대화 상자에서 원격 폴더(기본 ~)와 그곳에서 열 것을 고릅니다. 터미널, 또는 Claude·Codex 등 지원되는 CLI이며 원격 호스트에서 직접 로그인합니다. Claude와 Codex는 SSH 연결을 통해 Navide 도구를 쓰고, 도구 토큰은 그 pane 전용이라 닫으면 효력을 잃습니다. SSH pane은 Navide를 다시 시작하면 복원되고, 직접 열 때까지 연결하지 않습니다. 다시 연결하거나 다시 시작한 뒤 Navide는 Claude나 Codex pane을 세션 ID로 자기 대화에 다시 이으려 하며, 같은 폴더의 다른 대화로 이어지지 않습니다. 이어 갈 수 없으면 새 대화를 시작하고 그렇게 알려 줍니다. 로그인된 호스트에서는 아직 검증되지 않았고, Codex의 세션 ID는 /proc나 lsof가 있는 호스트에서만 찾을 수 있습니다.',
        'es-ES': 'SSH Remote abre CLI (experimental): el diálogo pide una carpeta remota (~ por defecto) y qué abrir allí: un terminal, o Claude, Codex u otra CLI compatible, con su propio inicio de sesión en el host. Claude y Codex usan las herramientas de Navide a través de la conexión SSH, con un token de herramientas creado solo para ese pane que deja de valer al cerrarlo. Los panes SSH vuelven tras reiniciar Navide y esperan a que los abras. Tras una reconexión o un reinicio, Navide intenta continuar la propia conversación de un pane de Claude o Codex por su id de sesión, nunca otra de la misma carpeta; si no puede, empieza una nueva y lo dice. Esto aún no se ha verificado en un host con la sesión iniciada, y el id de sesión de Codex solo se encuentra en hosts con /proc o lsof.',
        'fr-FR': 'SSH Remote ouvre des CLI (expérimental) — la boîte de dialogue demande un dossier distant (~ par défaut) et ce qu’il faut y ouvrir : un terminal, ou Claude, Codex ou une autre CLI prise en charge, connectée sur l’hôte lui-même. Claude et Codex utilisent les outils de Navide par la connexion SSH, avec un jeton d’outils créé pour ce seul pane et invalide dès sa fermeture. Les panes SSH reviennent après un redémarrage de Navide et attendent que vous les ouvriez. Après une reconnexion ou un redémarrage, Navide tente de reprendre la propre conversation d’un pane Claude ou Codex par son identifiant de session, jamais une autre du même dossier ; s’il ne le peut pas, il en commence une nouvelle et le signale. Cela n’a pas encore été vérifié sur un hôte connecté, et l’identifiant de session de Codex n’est trouvé que sur les hôtes dotés de /proc ou lsof.',
        'de-DE': 'SSH Remote öffnet CLIs (experimentell): Der Dialog fragt nach einem entfernten Ordner (standardmäßig ~) und danach, was dort geöffnet wird: ein Terminal oder Claude, Codex oder eine andere unterstützte CLI, angemeldet auf dem Host selbst. Claude und Codex nutzen die Navide-Werkzeuge über die SSH-Verbindung, mit einem Werkzeug-Token nur für diesen Bereich, das beim Schließen ungültig wird. SSH-Bereiche kommen nach einem Neustart von Navide zurück und warten, bis Sie sie öffnen. Nach einer erneuten Verbindung oder einem Neustart versucht Navide, das eigene Gespräch eines Claude- oder Codex-Bereichs über seine Sitzungs-ID fortzusetzen, nie ein anderes im selben Ordner; geht das nicht, beginnt er ein neues und sagt es. Auf einem angemeldeten Host ist das noch nicht geprüft, und die Sitzungs-ID von Codex wird nur auf Hosts mit /proc oder lsof gefunden.',
        'pt-BR': 'SSH Remote abre CLIs (experimental): o diálogo pede uma pasta remota (~ por padrão) e o que abrir lá: um terminal, ou Claude, Codex ou outra CLI compatível, com login no próprio host. Claude e Codex usam as ferramentas do Navide pela conexão SSH, com um token de ferramentas criado só para aquele pane, que deixa de valer quando ele fecha. Os panes SSH voltam depois que o Navide reinicia e esperam você abri-los. Depois de uma reconexão ou reinício, o Navide tenta continuar a própria conversa de um pane do Claude ou do Codex pelo id de sessão, nunca outra da mesma pasta; quando não consegue, começa uma nova e avisa. Isso ainda não foi verificado em um host com login feito, e o id de sessão do Codex só é encontrado em hosts com /proc ou lsof.',
        'ru-RU': 'SSH Remote открывает CLI (экспериментально): в диалоге указываются удалённая папка (по умолчанию ~) и что в ней открыть: терминал или Claude, Codex либо другой поддерживаемый CLI, который входит в аккаунт на самом хосте. Claude и Codex пользуются инструментами Navide через SSH-соединение с токеном, созданным только для этой панели и недействительным после её закрытия. SSH-панели восстанавливаются после перезапуска Navide и ждут, пока вы их откроете. После переподключения или перезапуска Navide пытается продолжить собственный разговор панели Claude или Codex по идентификатору сессии и никогда не подхватывает другой из той же папки; если продолжить нельзя, она начинает новый и сообщает об этом. На хосте с выполненным входом это ещё не проверено, а идентификатор сессии Codex находится только на хостах с /proc или lsof.',
        'vi-VN': 'SSH Remote mở được CLI (thử nghiệm): hộp thoại nhận thư mục từ xa (mặc định ~) và thứ cần mở ở đó: terminal, hoặc Claude, Codex hay CLI được hỗ trợ khác, tự đăng nhập trên máy chủ đó. Claude và Codex dùng công cụ của Navide qua kết nối SSH, với token công cụ chỉ dành cho pane đó và mất hiệu lực khi đóng. Pane SSH được khôi phục sau khi Navide khởi động lại và chờ bạn mở. Sau khi kết nối lại hoặc khởi động lại, Navide cố tiếp tục đúng cuộc trò chuyện của pane Claude hoặc Codex theo session id, không nối vào cuộc khác trong cùng thư mục; khi không được, pane bắt đầu cuộc mới và báo cho bạn. Điều này chưa được kiểm chứng trên máy chủ đã đăng nhập, và session id của Codex chỉ tìm được trên máy chủ có /proc hoặc lsof.',
      },
      {
        'zh-TW': 'Telegram /status 分格明細：每個分格一張卡，寫出 CLI、模型與 effort、目前用的帳號、最接近上限的額度與重置時間、是否執行中、最後動作，以及卡住的分格正在問什麼。私聊顯示完整信箱，群組裡一律遮罩。分格很多時，閒置的會收成一行，回覆塞得進一則訊息。',
        'en-US': 'Per-pane cards in Telegram /status: one card per pane with its CLI, model and effort, the account it runs on, the quota closest to its limit and when it resets, whether it is running, its last action and what a stuck pane is asking. A direct chat shows the account’s whole email; a group chat keeps it masked. With many panes, the idle ones fold into one line, so the reply fits one message.',
        'ja-JP': 'Telegram /status のペインごとのカード：ペインごとに 1 枚、CLI、モデルと effort、いま使っているアカウント、上限に最も近い使用量とリセット時刻、実行中かどうか、最後の操作、止まっているペインが何を尋ねているかを表示します。個別チャットではメールアドレスをすべて表示し、グループでは伏せたままです。ペインが多いときはアイドルのものを 1 行にまとめ、返信が 1 通に収まります。',
        'zh-CN': 'Telegram /status 分格明细：每个分格一张卡，写出 CLI、模型与 effort、当前使用的账号、最接近上限的额度与重置时间、是否运行中、最后动作，以及卡住的分格正在问什么。私聊显示完整邮箱，群组里一律遮蔽。分格很多时，空闲的会收成一行，回复能放进一条消息。',
        'ko-KR': 'Telegram /status pane별 카드: pane마다 카드 한 장에 CLI, 모델과 effort, 지금 쓰는 계정, 한도에 가장 가까운 사용량과 초기화 시각, 실행 중 여부, 마지막 동작, 멈춘 pane이 묻고 있는 내용을 보여 줍니다. 개인 채팅에서는 이메일 전체를 보여 주고, 그룹 채팅에서는 가려 둡니다. pane이 많으면 유휴 pane을 한 줄로 묶어 답장이 메시지 하나에 들어갑니다.',
        'es-ES': 'Tarjetas por pane en /status de Telegram: una tarjeta por pane con su CLI, modelo y esfuerzo, la cuenta que usa, la cuota más cerca de su límite y cuándo se reinicia, si se está ejecutando, su última acción y qué pregunta un pane atascado. Un chat directo muestra el correo completo de la cuenta; un chat de grupo lo mantiene oculto. Con muchos panes, los inactivos se agrupan en una línea para que la respuesta quepa en un mensaje.',
        'fr-FR': 'Cartes par pane dans /status sur Telegram — une carte par pane avec sa CLI, son modèle et son effort, le compte qu’il utilise, le quota le plus proche de sa limite et sa réinitialisation, s’il tourne, sa dernière action et ce que demande un pane bloqué. Une discussion directe affiche l’e-mail complet du compte ; une discussion de groupe le garde masqué. Avec beaucoup de panes, ceux au repos tiennent sur une ligne, pour que la réponse tienne en un message.',
        'de-DE': 'Karten pro Bereich in Telegram /status: eine Karte je Bereich mit CLI, Modell und Effort, dem verwendeten Konto, dem Kontingent, das seinem Limit am nächsten ist, samt Zurücksetzung, ob er läuft, seiner letzten Aktion und dem, was ein hängender Bereich fragt. Ein Direktchat zeigt die vollständige E-Mail-Adresse des Kontos, ein Gruppenchat hält sie maskiert. Bei vielen Bereichen werden die untätigen zu einer Zeile zusammengefasst, damit die Antwort in eine Nachricht passt.',
        'pt-BR': 'Cartões por pane no /status do Telegram: um cartão por pane com a CLI, o modelo e o esforço, a conta em uso, a cota mais perto do limite e quando ela reinicia, se está rodando, a última ação e o que um pane travado está perguntando. Um chat direto mostra o e-mail completo da conta; um chat em grupo o mantém mascarado. Com muitos panes, os ociosos viram uma linha só, para a resposta caber em uma mensagem.',
        'ru-RU': 'Карточки панелей в /status в Telegram: по карточке на панель — CLI, модель и effort, используемый аккаунт, квота, ближе всего к лимиту, и время её сброса, работает ли панель, её последнее действие и о чём спрашивает зависшая панель. В личном чате виден полный адрес почты аккаунта, в групповом он скрыт. Когда панелей много, простаивающие сворачиваются в одну строку, чтобы ответ уместился в одно сообщение.',
        'vi-VN': 'Thẻ từng pane trong /status của Telegram: mỗi pane một thẻ ghi CLI, mô hình và effort, tài khoản đang dùng, hạn mức gần chạm giới hạn nhất và thời điểm đặt lại, có đang chạy không, thao tác cuối và pane đang kẹt đang hỏi gì. Trò chuyện riêng hiện đầy đủ email của tài khoản; trò chuyện nhóm vẫn che đi. Khi có nhiều pane, các pane rảnh gộp thành một dòng để câu trả lời vừa một tin nhắn.',
      },
      {
        'zh-TW': 'Telegram 通知只送到該送的地方：帳號登入、外掛暫停、Shipped Log 日報和額度切換的通知，原本會發給每一個連結的 bot。現在日報只送該工作區的聊天，登入和外掛暫停通知只送 Navide 主 bot，額度切換只送被切換分格所在的聊天。',
        'en-US': 'Telegram notices go only where they belong: account sign-in, plugin pause, Shipped Log digest and quota switch notices went to every linked bot. The digest now goes to the chats of its own workspace, sign-in and plugin pause notices to the main Navide bot, and quota switch notices to the chats of the panes that were switched.',
        'ja-JP': 'Telegram の通知は届くべきところだけに：アカウントのサインイン、プラグインの一時停止、Shipped Log の日報、使用量による切り替えの通知は、これまで連携しているすべての bot に届いていました。今後、日報はそのワークスペースのチャットだけに、サインインとプラグインの一時停止の通知は Navide のメイン bot だけに、切り替えの通知は切り替えたペインのチャットだけに届きます。',
        'zh-CN': 'Telegram 通知只发到该发的地方：账号登录、插件暂停、Shipped Log 日报和额度切换的通知，原来会发给每一个连接的 bot。现在日报只发该工作区的聊天，登录和插件暂停通知只发 Navide 主 bot，额度切换只发被切换分格所在的聊天。',
        'ko-KR': 'Telegram 알림은 받을 곳에만: 계정 로그인, 플러그인 일시 중지, Shipped Log 일일 보고, 사용량 전환 알림이 지금까지는 연결된 모든 bot으로 갔습니다. 이제 일일 보고는 해당 워크스페이스의 채팅으로만, 로그인과 플러그인 일시 중지 알림은 Navide 메인 bot으로만, 전환 알림은 전환된 pane의 채팅으로만 갑니다.',
        'es-ES': 'Los avisos de Telegram llegan solo a donde deben: los avisos de inicio de sesión, pausa de complementos, resumen de Shipped Log y cambio por cuota iban a todos los bots vinculados. Ahora el resumen va a los chats de su propio espacio de trabajo, los de inicio de sesión y pausa de complementos al bot principal de Navide, y los de cambio por cuota a los chats de los panes que se cambiaron.',
        'fr-FR': 'Les notifications Telegram ne vont plus que là où elles doivent — les notifications de connexion de compte, de pause de plugin, de résumé Shipped Log et de bascule de quota partaient vers tous les bots liés. Désormais, le résumé va aux discussions de son propre espace de travail, les notifications de connexion et de pause de plugin au bot principal de Navide, et celles de bascule de quota aux discussions des panes basculés.',
        'de-DE': 'Telegram-Hinweise nur noch dorthin, wo sie hingehören: Hinweise zur Kontoanmeldung, zu pausierten Plug-ins, der Shipped-Log-Tagesbericht und Hinweise zum Kontingentwechsel gingen an jeden verknüpften Bot. Jetzt geht der Tagesbericht an die Chats des eigenen Arbeitsbereichs, Anmelde- und Plug-in-Hinweise an den Navide-Hauptbot und Hinweise zum Kontingentwechsel an die Chats der gewechselten Bereiche.',
        'pt-BR': 'Avisos do Telegram só onde devem chegar: os avisos de login de conta, pausa de plug-in, resumo do Shipped Log e troca por cota iam para todos os bots vinculados. Agora o resumo vai para os chats do próprio espaço de trabalho, os de login e pausa de plug-in para o bot principal do Navide, e os de troca por cota para os chats dos panes que foram trocados.',
        'ru-RU': 'Уведомления Telegram — только туда, куда нужно: уведомления о входе в аккаунт, паузе плагина, сводка Shipped Log и уведомления о смене аккаунта по квоте раньше приходили во все привязанные боты. Теперь сводка приходит в чаты своей рабочей области, уведомления о входе и паузе плагина — в главный бот Navide, а о смене по квоте — в чаты переключённых панелей.',
        'vi-VN': 'Thông báo Telegram chỉ gửi đến đúng nơi: thông báo đăng nhập tài khoản, tạm dừng plugin, bản tóm tắt Shipped Log và chuyển tài khoản do hạn mức trước đây gửi đến mọi bot đã liên kết. Giờ bản tóm tắt chỉ gửi đến các cuộc trò chuyện của workspace đó, thông báo đăng nhập và tạm dừng plugin chỉ gửi đến bot chính của Navide, còn thông báo chuyển tài khoản chỉ gửi đến cuộc trò chuyện của các pane đã được chuyển.',
      },
      {
        'zh-TW': '第三方外掛開發者：「設定 → Navide 市集 → 開發者 → Testplace」可以直接在 App 裡管理外掛的測試版和公開測試碼：送審、建立測試碼、撤銷測試碼，邀請人數也不再卡在 100 位。新增 navide-plugin yank 撤回已發佈的版本。安裝指令改成從 GitHub Release plugin-packages-1.0.1 取得，不經 npm。',
        'en-US': 'For Navide plugin developers: Settings → Navide Marketplace → Developer → Testplace manages a plugin’s test builds and public test codes in the App: send a build to review, create a code, revoke one. Testplace invitations no longer stop at 100 testers, navide-plugin yank withdraws a published version, and the install commands take the packages from the GitHub Release plugin-packages-1.0.1 rather than npm.',
        'ja-JP': 'Navide プラグインの開発者向け：「設定 → Navide マーケットプレイス → 開発者 → Testplace」で、プラグインのテストビルドと公開テストコードを App の中で管理できます。審査への提出、コードの作成、コードの取り消しができ、招待できる人数も 100 人で止まらなくなりました。公開済みのバージョンを取り下げる navide-plugin yank も追加しました。インストールコマンドは npm ではなく GitHub Release plugin-packages-1.0.1 からパッケージを取得します。',
        'zh-CN': '第三方插件开发者：“设置 → Navide 市场 → 开发者 → Testplace”可以直接在 App 里管理插件的测试版和公开测试码：提交审核、创建测试码、撤销测试码，邀请人数也不再卡在 100 位。新增 navide-plugin yank 撤回已发布的版本。安装命令改为从 GitHub Release plugin-packages-1.0.1 获取，不经过 npm。',
        'ko-KR': 'Navide 플러그인 개발자: 설정 → Navide 마켓플레이스 → 개발자 → Testplace에서 플러그인의 테스트 빌드와 공개 테스트 코드를 App 안에서 관리합니다. 심사 제출, 코드 만들기, 코드 취소가 가능하고, 초대 인원도 더 이상 100명에서 막히지 않습니다. 게시한 버전을 거둬들이는 navide-plugin yank가 추가되었고, 설치 명령은 npm이 아니라 GitHub Release plugin-packages-1.0.1에서 패키지를 가져옵니다.',
        'es-ES': 'Para quienes desarrollan complementos de Navide: Ajustes → Navide Marketplace → Desarrollador → Testplace gestiona en la App las compilaciones de prueba y los códigos de prueba públicos: enviar una compilación a revisión, crear un código y revocarlo. Las invitaciones de Testplace ya no se detienen en 100 testers, navide-plugin yank retira una versión publicada y los comandos de instalación toman los paquetes de la GitHub Release plugin-packages-1.0.1 en lugar de npm.',
        'fr-FR': 'Pour les développeurs de plugins Navide — Réglages → Navide Marketplace → Développeur → Testplace gère dans l’App les versions de test et les codes de test publics d’un plugin : envoyer une version à l’examen, créer un code, en révoquer un. Les invitations Testplace ne s’arrêtent plus à 100 testeurs, navide-plugin yank retire une version publiée, et les commandes d’installation prennent les paquets dans la GitHub Release plugin-packages-1.0.1 plutôt que sur npm.',
        'de-DE': 'Für Navide-Plug-in-Entwickler: Einstellungen → Navide Marketplace → Entwickler → Testplace verwaltet die Test-Builds und öffentlichen Testcodes eines Plug-ins direkt in der App: einen Build zur Prüfung einreichen, einen Code erstellen, einen Code widerrufen. Testplace-Einladungen enden nicht mehr bei 100 Testern, navide-plugin yank zieht eine veröffentlichte Version zurück, und die Installationsbefehle holen die Pakete aus dem GitHub Release plugin-packages-1.0.1 statt von npm.',
        'pt-BR': 'Para quem desenvolve plug-ins do Navide: Configurações → Navide Marketplace → Desenvolvedor → Testplace gerencia no App os builds de teste e os códigos de teste públicos de um plug-in: enviar um build para revisão, criar um código e revogar um. Os convites do Testplace não param mais em 100 testadores, navide-plugin yank retira uma versão publicada e os comandos de instalação pegam os pacotes da GitHub Release plugin-packages-1.0.1 em vez do npm.',
        'ru-RU': 'Для разработчиков плагинов Navide: в «Настройки → Navide Marketplace → Разработчик → Testplace» тестовые сборки и публичные тестовые коды плагина управляются прямо в App: отправить сборку на проверку, создать код, отозвать код. Приглашения в Testplace больше не ограничены 100 тестировщиками, navide-plugin yank отзывает опубликованную версию, а команды установки берут пакеты из GitHub Release plugin-packages-1.0.1, а не из npm.',
        'vi-VN': 'Cho nhà phát triển plugin Navide: Cài đặt → Navide Marketplace → Nhà phát triển → Testplace quản lý ngay trong App các bản thử nghiệm và mã thử nghiệm công khai của plugin: gửi bản dựng đi duyệt, tạo mã, thu hồi mã. Lời mời Testplace không còn dừng ở 100 người thử, navide-plugin yank rút lại một phiên bản đã phát hành, và lệnh cài đặt lấy gói từ GitHub Release plugin-packages-1.0.1 thay vì npm.',
      },
      {
        'zh-TW': '排程每日次數改由你決定：「設定 → 一般 → 排程」可以調整每個排程、每個 agent 排程，以及所有 agent 排程加總每天最多跑幾次，每一項都可以選「不限制」。預設值（24、288、300）不變，你沒改之前行為完全一樣。',
        'en-US': 'Scheduler daily runs are yours to set: Settings → General → Scheduler sets how many times a day each job, each agent job and all agent jobs together may run, and each can be No cap. The defaults (24, 288 and 300) are unchanged, so nothing behaves differently until you change them.',
        'ja-JP': 'スケジュールの 1 日の実行回数を自分で決められるように：「設定 → 一般 → スケジュール」で、ジョブごと、エージェントのジョブごと、エージェントのジョブ全体の 1 日の最大実行回数を設定でき、どれも「無制限」を選べます。既定値（24、288、300）は変わらないので、変更するまで動作は同じです。',
        'zh-CN': '调度每日次数改由你决定：“设置 → 一般 → 调度”可以调整每个任务、每个 agent 任务，以及所有 agent 任务合计每天最多运行几次，每一项都可以选“不限”。默认值（24、288、300）不变，你修改之前行为完全一样。',
        'ko-KR': '예약 작업의 하루 실행 횟수를 직접 정합니다: 설정 → 일반 → 예약에서 작업마다, 에이전트 작업마다, 에이전트 작업 전체가 하루에 최대 몇 번 실행될지 정하며, 각각 제한 없음을 고를 수 있습니다. 기본값(24, 288, 300)은 그대로라서 바꾸기 전까지 동작은 같습니다.',
        'es-ES': 'Las ejecuciones diarias del programador las decides tú: Ajustes → General → Programador fija cuántas veces al día puede ejecutarse cada tarea, cada tarea de agente y todas las tareas de agentes juntas, y cada valor puede ser Sin tope. Los valores por defecto (24, 288 y 300) no cambian, así que nada se comporta distinto hasta que los cambies.',
        'fr-FR': 'Les exécutions quotidiennes du planificateur sont à vous de régler — Réglages → Général → Planificateur fixe combien de fois par jour peuvent s’exécuter chaque tâche, chaque tâche d’agent et l’ensemble des tâches d’agents, et chaque valeur peut être Sans plafond. Les valeurs par défaut (24, 288 et 300) ne changent pas, donc rien ne se comporte autrement tant que vous ne les modifiez pas.',
        'de-DE': 'Die täglichen Läufe des Zeitplans legen Sie fest: Einstellungen → Allgemein → Zeitplan bestimmt, wie oft am Tag jeder Auftrag, jeder Agentenauftrag und alle Agentenaufträge zusammen laufen dürfen, und jeder Wert kann Ohne Obergrenze sein. Die Standardwerte (24, 288 und 300) bleiben gleich, also ändert sich nichts, bis Sie sie anpassen.',
        'pt-BR': 'As execuções diárias do agendador são você quem define: Configurações → Geral → Agendador define quantas vezes por dia cada tarefa, cada tarefa de agente e todas as tarefas de agentes juntas podem rodar, e cada valor pode ser Sem teto. Os padrões (24, 288 e 300) não mudam, então nada se comporta diferente até você alterá-los.',
        'ru-RU': 'Число запусков планировщика в день теперь задаёте вы: «Настройки → Общие → Планировщик» определяет, сколько раз в день может выполняться каждое задание, каждое задание агента и все задания агентов вместе, и для каждого можно выбрать «Без верхней границы». Значения по умолчанию (24, 288 и 300) не изменились, поэтому всё работает как прежде, пока вы их не поменяете.',
        'vi-VN': 'Số lần chạy mỗi ngày của Lịch chạy do bạn quyết định: Cài đặt → Chung → Lịch chạy đặt số lần tối đa mỗi ngày cho từng tác vụ, từng tác vụ của agent và tổng mọi tác vụ của agent, và mỗi mục đều có thể chọn Không đặt mức trần. Giá trị mặc định (24, 288 và 300) giữ nguyên, nên mọi thứ chạy như cũ cho đến khi bạn đổi.',
      },
    ],
  },
  {
    version: '0.2.47',
    title: {
      'zh-TW': '組織 Cloud：和組織成員、互連組織的機器配對，另有 SSH Remote 終端機分格（實驗功能）',
      'en-US': 'Organization Cloud: Pair With Machines Across Your Organization and Linked Organizations, Plus SSH Remote Terminal Panes (Experimental)',
      'ja-JP': '組織 Cloud：組織のメンバーや相互接続した組織のマシンとペアリング、SSH Remote のターミナルのペインも（実験的な機能）',
      'zh-CN': '组织 Cloud：和组织成员、互连组织的机器配对，另有 SSH Remote 终端分格（实验功能）',
      'ko-KR': '조직 Cloud: 내 조직 멤버와 연결된 조직의 기기와 페어링, SSH Remote 터미널 pane도 추가(실험 기능)',
      'es-ES': 'Navide Cloud para organizaciones: empareja máquinas de tu organización y de las organizaciones vinculadas, y panes de terminal SSH Remote (experimental)',
      'fr-FR': 'Navide Cloud pour les organisations : appairez les machines de votre organisation et des organisations reliées, et des panes de terminal SSH Remote (expérimental)',
      'de-DE': 'Navide Cloud für Organisationen: Rechner der eigenen und verbundener Organisationen koppeln, dazu SSH-Remote-Terminalbereiche (experimentell)',
      'pt-BR': 'Navide Cloud para organizações: pareie máquinas da sua organização e das organizações vinculadas, e panes de terminal SSH Remote (experimental)',
      'ru-RU': 'Navide Cloud для организаций: сопряжение с машинами своей и связанных организаций, а также панели терминала SSH Remote (экспериментально)',
      'vi-VN': 'Navide Cloud cho tổ chức: ghép đôi với máy của tổ chức mình và các tổ chức đã liên kết, kèm pane terminal SSH Remote (thử nghiệm)',
    },
    highlights: [
      {
        'zh-TW': '組織 Cloud：組織、成員和組織之間的互連都在 teams.navide.dev 管理，從「設定 → Navide Cloud → 組織」的「在 teams.navide.dev 管理」直接登入開啟。每台機器要不要公開給本組織成員、要不要公開給互連組織，由成員自己決定，預設都不公開。「組織」分頁依組織列出可以配對的機器，以及對方在線、比對中或已取消公開等狀態；配對沿用原本的六碼比對，卡片寫明對方的組織和擁有者，兩邊都按「一致」才算完成。',
        'en-US': 'Organization Cloud: organizations, their members and the links between organizations are managed at teams.navide.dev, which Settings → Navide Cloud → Organizations opens signed in (Manage on teams.navide.dev). Each member decides, machine by machine, whether to share it with their own organization and with linked organizations; nothing is shared by default. The Organizations tab lists the machines you can pair, by organization, with whether each is online, being compared or no longer shared. Pairing uses the same six-digit comparison as before: the card names the other machine’s organization and owner, and it is done only when both sides press Match.',
        'ja-JP': '組織 Cloud：組織、メンバー、組織どうしの相互接続は teams.navide.dev で管理します。「設定 → Navide Cloud → 組織」の「teams.navide.dev で管理」からサインインした状態で開けます。各マシンを自分の組織のメンバーや相互接続した組織に公開するかどうかはメンバーが自分で決め、既定ではどれも公開されません。「組織」タブには、ペアリングできるマシンが組織ごとに、オンライン・照合中・公開取り消しなどの状態と一緒に表示されます。ペアリングはこれまでどおり 6 桁の照合で、カードに相手の組織と所有者が表示され、双方が「一致」を押すと完了します。',
        'zh-CN': '组织 Cloud：组织、成员和组织之间的互连都在 teams.navide.dev 管理，从“设置 → Navide Cloud → 组织”的“在 teams.navide.dev 管理”直接登录打开。每台机器要不要公开给本组织成员、要不要公开给互连组织，由成员自己决定，默认都不公开。“组织”分页按组织列出可以配对的机器，以及对方在线、比对中或已取消公开等状态；配对沿用原本的六码比对，卡片写明对方的组织和拥有者，两边都按“一致”才算完成。',
        'ko-KR': '조직 Cloud: 조직과 멤버, 조직 간 연결은 teams.navide.dev에서 관리하며, 설정 → Navide Cloud → 조직의 teams.navide.dev에서 관리를 누르면 로그인된 상태로 열립니다. 각 기기를 내 조직 멤버와 연결된 조직에 공개할지는 멤버가 직접 정하며 기본값은 모두 비공개입니다. 조직 탭에는 페어링할 수 있는 기기가 조직별로 온라인, 비교 중, 공개 취소 같은 상태와 함께 표시됩니다. 페어링은 기존처럼 6자리 비교로 진행되며, 카드에 상대 기기의 조직과 소유자가 표시되고 양쪽이 모두 일치를 눌러야 완료됩니다.',
        'es-ES': 'Navide Cloud para organizaciones: las organizaciones, sus miembros y los vínculos entre organizaciones se gestionan en teams.navide.dev, que Ajustes → Navide Cloud → Organizaciones abre con la sesión iniciada (Gestionar en teams.navide.dev). Cada miembro decide, máquina por máquina, si la comparte con su organización y con las organizaciones vinculadas; por defecto no se comparte nada. La pestaña Organizaciones muestra las máquinas que puedes emparejar, agrupadas por organización, y si cada una está en línea, en comparación o ya no se comparte. El emparejamiento usa la misma comparación de seis dígitos de siempre: la tarjeta indica la organización y el propietario de la otra máquina, y termina solo cuando ambos lados pulsan «Coinciden».',
        'fr-FR': 'Navide Cloud pour les organisations — les organisations, leurs membres et les liens entre organisations se gèrent sur teams.navide.dev, que Réglages → Navide Cloud → Organisations ouvre déjà connecté (Gérer sur teams.navide.dev). Chaque membre décide, machine par machine, s’il la partage avec son organisation et avec les organisations reliées ; rien n’est partagé par défaut. L’onglet Organisations liste les machines que vous pouvez appairer, par organisation, en indiquant si chacune est en ligne, en cours de comparaison ou plus partagée. L’appairage passe toujours par la comparaison à six chiffres : la carte indique l’organisation et le propriétaire de l’autre machine, et il n’est terminé que lorsque les deux côtés appuient sur « Identique ».',
        'de-DE': 'Navide Cloud für Organisationen: Organisationen, ihre Mitglieder und die Verbindungen zwischen Organisationen werden auf teams.navide.dev verwaltet; Einstellungen → Navide Cloud → Organisationen öffnet die Seite bereits angemeldet (Auf teams.navide.dev verwalten). Jedes Mitglied entscheidet Rechner für Rechner, ob er für die eigene Organisation und für verbundene Organisationen freigegeben wird; standardmäßig ist nichts freigegeben. Der Tab Organisationen listet die koppelbaren Rechner nach Organisation, jeweils mit Status wie online, Vergleich läuft oder nicht mehr freigegeben. Gekoppelt wird wie bisher per sechsstelligem Vergleich: Die Karte nennt Organisation und Besitzer des anderen Rechners, fertig ist es erst, wenn beide Seiten „Stimmt überein“ drücken.',
        'pt-BR': 'Navide Cloud para organizações: organizações, seus membros e os vínculos entre organizações são gerenciados em teams.navide.dev, que Configurações → Navide Cloud → Organizações abre já com login (Gerenciar em teams.navide.dev). Cada membro decide, máquina por máquina, se a compartilha com a própria organização e com as organizações vinculadas; nada é compartilhado por padrão. A aba Organizações lista as máquinas que você pode parear, por organização, mostrando se cada uma está online, em comparação ou não é mais compartilhada. O pareamento usa a mesma comparação de seis dígitos de antes: o cartão mostra a organização e o dono da outra máquina, e só termina quando os dois lados tocam em “Coincidem”.',
        'ru-RU': 'Navide Cloud для организаций: организации, их участники и связи между организациями управляются на teams.navide.dev, а «Настройки → Navide Cloud → Организации» открывает сайт уже с выполненным входом («Управлять на teams.navide.dev»). Каждый участник сам решает для каждой машины, открывать ли её своей организации и связанным организациям; по умолчанию ничего не открыто. На вкладке «Организации» машины, с которыми можно выполнить сопряжение, сгруппированы по организациям, и у каждой виден статус: в сети, идёт сравнение или больше не открыта. Сопряжение по-прежнему идёт через сравнение шести цифр: карточка называет организацию и владельца другой машины, а завершается оно, только когда обе стороны нажмут «Совпадает».',
        'vi-VN': 'Navide Cloud cho tổ chức: tổ chức, thành viên và liên kết giữa các tổ chức được quản lý trên teams.navide.dev; Cài đặt → Navide Cloud → Tổ chức mở trang này khi đã đăng nhập sẵn (Quản lý trên teams.navide.dev). Mỗi thành viên tự quyết định từng máy có chia sẻ cho tổ chức của mình và cho các tổ chức đã liên kết hay không; mặc định không chia sẻ gì. Thẻ Tổ chức liệt kê các máy có thể ghép đôi theo từng tổ chức, kèm trạng thái trực tuyến, đang so sánh hoặc đã ngừng chia sẻ. Ghép đôi vẫn dùng phép so sánh sáu chữ số như trước: thẻ ghi rõ tổ chức và chủ sở hữu của máy bên kia, và chỉ hoàn tất khi cả hai bên đều bấm “Khớp”.',
      },
      {
        'zh-TW': '撤銷後配對會降級：組織互連被撤銷、成員被移出或機器取消公開時，透過它建立的配對會降級、不再收訊息，但不會刪除；卡片寫明原因、日期和怎樣才能再配對，為它設的一鍵允許規則也跟著失效。可能讓組織機器進來的規則，規則編輯器會加註說明。',
        'en-US': 'Revoking downgrades pairings: when a link is revoked, a member removed or a machine no longer shared, the pairings made through it are downgraded and stop accepting messages, but are not deleted. The card says why, since when and how the machine can be paired again, and one-click rules written for them lapse with them. A rule that can also let in a machine paired through an organization says so in the rule editor.',
        'ja-JP': '取り消すとペアリングは格下げ：組織の相互接続が取り消された、メンバーが外された、マシンの公開が取り消されたときは、それを通じたペアリングが格下げされてメッセージを受け付けなくなりますが、削除はされません。カードには理由、日付、もう一度ペアリングする方法が表示され、そのペアリング用のワンクリック許可ルールも一緒に無効になります。組織のマシンも通す可能性のあるルールには、ルール編集画面で注記が付きます。',
        'zh-CN': '撤销后配对会降级：组织互连被撤销、成员被移出或机器取消公开时，通过它建立的配对会降级、不再接收消息，但不会删除；卡片写明原因、日期和怎样才能再配对，为它设的一键允许规则也随之失效。可能让组织机器进来的规则，规则编辑器会加注说明。',
        'ko-KR': '연결을 해제하면 페어링이 격하됩니다: 조직 연결이 해제되거나 멤버가 제외되거나 기기 공개가 취소되면, 그것을 통해 맺은 페어링은 격하되어 메시지를 받지 않지만 삭제되지는 않습니다. 카드에 이유와 날짜, 다시 페어링하는 방법이 표시되며, 그 페어링을 위해 만든 원클릭 허용 규칙도 함께 효력을 잃습니다. 조직 기기도 들여보낼 수 있는 규칙에는 규칙 편집기에 안내가 붙습니다.',
        'es-ES': 'Revocar degrada los emparejamientos: cuando se revoca un vínculo, se quita a un miembro o una máquina deja de compartirse, los emparejamientos hechos a través de él se degradan y dejan de aceptar mensajes, pero no se borran. La tarjeta explica el motivo, desde cuándo y cómo volver a emparejar la máquina, y las reglas de permiso con un clic creadas para ellos caducan con ellos. Una regla que también puede dejar pasar una máquina emparejada a través de una organización lo indica en el editor de reglas.',
        'fr-FR': 'Révoquer rétrograde les appairages — quand un lien est révoqué, un membre retiré ou une machine plus partagée, les appairages faits par ce biais sont rétrogradés et n’acceptent plus de messages, sans être supprimés. La carte indique pourquoi, depuis quand et comment appairer de nouveau la machine, et les règles d’autorisation en un clic écrites pour eux expirent avec eux. Une règle qui peut aussi laisser entrer une machine appairée via une organisation le signale dans l’éditeur de règles.',
        'de-DE': 'Aufheben stuft Kopplungen herab: Wird eine Verbindung aufgehoben, ein Mitglied entfernt oder ein Rechner nicht mehr freigegeben, werden die darüber entstandenen Kopplungen herabgestuft und nehmen keine Nachrichten mehr an, werden aber nicht gelöscht. Die Karte nennt Grund, Datum und wie sich der Rechner erneut koppeln lässt, und Ein-Klick-Regeln für diese Kopplungen verfallen mit ihnen. Eine Regel, die auch einen über eine Organisation gekoppelten Rechner hereinlassen kann, weist im Regeleditor darauf hin.',
        'pt-BR': 'Revogar rebaixa os pareamentos: quando um vínculo é revogado, um membro é removido ou uma máquina deixa de ser compartilhada, os pareamentos feitos por ele são rebaixados e param de aceitar mensagens, mas não são apagados. O cartão diz o motivo, desde quando e como parear a máquina de novo, e as regras de permissão com um clique criadas para eles perdem a validade junto. Uma regra que também pode deixar entrar uma máquina pareada por meio de uma organização avisa isso no editor de regras.',
        'ru-RU': 'Отзыв понижает сопряжения: когда связь отозвана, участник удалён или машина больше не открыта, сопряжения, созданные через неё, понижаются и перестают принимать сообщения, но не удаляются. Карточка объясняет причину, дату и как снова выполнить сопряжение, а правила разрешения в один клик, созданные для них, теряют силу вместе с ними. Правило, которое может пропустить и машину, сопряжённую через организацию, отмечает это в редакторе правил.',
        'vi-VN': 'Thu hồi sẽ hạ cấp ghép đôi: khi liên kết bị thu hồi, thành viên bị xóa khỏi tổ chức hoặc máy ngừng chia sẻ, các ghép đôi tạo qua đó bị hạ cấp và không nhận tin nhắn nữa, nhưng không bị xóa. Thẻ ghi rõ lý do, thời điểm và cách ghép đôi lại, và các quy tắc cho phép một chạm tạo cho chúng cũng hết hiệu lực theo. Quy tắc nào có thể cho cả máy ghép đôi qua tổ chức đi vào sẽ được ghi chú trong trình chỉnh sửa quy tắc.',
      },
      {
        'zh-TW': 'SSH Remote：打開「設定 → 一般 → 實驗功能 → 遠端容器分格」後，＋ 選單的「終端機」下方會多出「SSH Remote…」。填主機、使用者、連接埠（預設 22）與私鑰路徑後按「連線」，Navide 會先檢查主機，再開一個在那台主機上執行 shell 的終端機分格，並記住最近連線。連線中斷會自動重新連線；連不上、金鑰被拒或主機驗證失敗時，會用白話說明原因。',
        'en-US': 'SSH Remote: with Settings → General → Experimental features → Remote container panes on, the ＋ menu shows SSH Remote… below Terminal. Enter a host, user, port (22 by default) and private key path, then Connect: Navide checks the host and opens a terminal pane whose shell runs there, and remembers recent connections. A dropped connection reconnects on its own, and when the host can’t be reached, the key is refused or the host can’t be verified, the pane says so in plain words.',
        'ja-JP': 'SSH Remote：「設定 → 一般 → 実験的な機能 → リモートコンテナのペイン」をオンにすると、＋ メニューの「ターミナル」の下に「SSH Remote…」が表示されます。ホスト、ユーザー、ポート（既定は 22）、秘密鍵のパスを入れて「接続」を押すと、Navide がホストを確認し、そのホスト上でシェルが動くターミナルのペインを開き、最近の接続を覚えます。接続が切れると自動で再接続し、接続できない・鍵が拒否された・ホストを確認できないときは、その理由をわかりやすく表示します。',
        'zh-CN': 'SSH Remote：打开“设置 → 一般 → 实验功能 → 远程容器分格”后，＋ 菜单的“终端”下方会出现“SSH Remote…”。填写主机、用户、端口（默认 22）和私钥路径后点“连接”，Navide 会先检查主机，再打开一个在那台主机上运行 shell 的终端分格，并记住最近连接。连接中断会自动重新连接；连不上、密钥被拒或主机验证失败时，会用通俗的话说明原因。',
        'ko-KR': 'SSH Remote: 설정 → 일반 → 실험 기능 → 원격 컨테이너 pane을 켜면 ＋ 메뉴의 터미널 아래에 SSH Remote…가 나타납니다. 호스트, 사용자, 포트(기본 22), 개인 키 경로를 입력하고 연결을 누르면 Navide가 호스트를 확인한 뒤 그곳에서 셸이 실행되는 터미널 pane을 열고 최근 연결을 기억합니다. 연결이 끊기면 알아서 다시 연결하며, 연결할 수 없거나 키가 거부되었거나 호스트를 확인할 수 없으면 그 이유를 쉬운 말로 알려 줍니다.',
        'es-ES': 'SSH Remote: con Ajustes → General → Funciones experimentales → Panes de contenedor remoto activado, el menú ＋ muestra SSH Remote… debajo de Terminal. Indica host, usuario, puerto (22 por defecto) y la ruta de la clave privada y pulsa Conectar: Navide comprueba el host, abre un pane de terminal cuyo shell se ejecuta allí y recuerda las conexiones recientes. Si la conexión se corta, se reconecta sola, y si no se puede llegar al host, se rechaza la clave o no se puede verificar el host, el pane lo explica con palabras sencillas.',
        'fr-FR': 'SSH Remote — avec Réglages → Général → Fonctions expérimentales → Panes de conteneur distant activé, le menu ＋ affiche SSH Remote… sous Terminal. Saisissez l’hôte, l’utilisateur, le port (22 par défaut) et le chemin de la clé privée, puis Se connecter : Navide vérifie l’hôte, ouvre un pane de terminal dont le shell s’exécute là-bas et mémorise les connexions récentes. Une connexion perdue se rétablit toute seule, et si l’hôte est injoignable, la clé refusée ou l’hôte impossible à vérifier, le pane l’explique simplement.',
        'de-DE': 'SSH Remote: Mit Einstellungen → Allgemein → Experimentelle Funktionen → Remote-Container-Bereiche zeigt das ＋-Menü unter Terminal den Eintrag SSH Remote…. Host, Benutzer, Port (standardmäßig 22) und Pfad zum privaten Schlüssel eingeben und Verbinden wählen: Navide prüft den Host, öffnet einen Terminalbereich, dessen Shell dort läuft, und merkt sich die letzten Verbindungen. Reißt die Verbindung ab, verbindet er sich von selbst neu; ist der Host nicht erreichbar, wird der Schlüssel abgelehnt oder lässt sich der Host nicht verifizieren, sagt der Bereich das in einfachen Worten.',
        'pt-BR': 'SSH Remote: com Configurações → Geral → Recursos experimentais → Panes de contêiner remoto ligado, o menu ＋ mostra SSH Remote… abaixo de Terminal. Informe host, usuário, porta (22 por padrão) e o caminho da chave privada e clique em Conectar: o Navide verifica o host, abre um pane de terminal cujo shell roda lá e lembra as conexões recentes. Se a conexão cair, ele se reconecta sozinho, e quando o host não responde, a chave é recusada ou o host não pode ser verificado, o pane explica o motivo em palavras simples.',
        'ru-RU': 'SSH Remote: если включить «Настройки → Общие → Экспериментальные функции → Панели удалённого контейнера», в меню ＋ под «Терминалом» появится SSH Remote…. Укажите хост, пользователя, порт (по умолчанию 22) и путь к закрытому ключу и нажмите «Подключить»: Navide проверит хост, откроет панель терминала, оболочка которой работает там, и запомнит недавние подключения. При обрыве соединения панель переподключается сама, а если хост недоступен, ключ отклонён или хост не удаётся проверить, она простыми словами объясняет причину.',
        'vi-VN': 'SSH Remote: khi bật Cài đặt → Chung → Tính năng thử nghiệm → Pane container từ xa, menu ＋ hiện SSH Remote… bên dưới Terminal. Nhập máy chủ, người dùng, cổng (mặc định 22) và đường dẫn khóa riêng rồi bấm Kết nối: Navide kiểm tra máy chủ, mở một pane terminal chạy shell trên máy đó và ghi nhớ các kết nối gần đây. Khi mất kết nối, pane tự kết nối lại; nếu không kết nối được, khóa bị từ chối hoặc không xác minh được máy chủ, pane sẽ giải thích lý do bằng lời dễ hiểu.',
      },
      {
        'zh-TW': '金鑰只留在這台電腦：只記住私鑰的路徑，不讀取、不複製私鑰，SSH agent 轉送一律關閉；最近連線只存在本機，不會進雲端同步或匯出的設定包。',
        'en-US': 'Keys stay on this computer: only the private key’s path is saved, the key is never read or copied, and SSH agent forwarding is always off. Recent connections stay on this computer and are not part of cloud sync or an exported settings bundle.',
        'ja-JP': '鍵はこのコンピューターから出ません。保存するのは秘密鍵のパスだけで、鍵を読み取ったりコピーしたりせず、SSH agent 転送は常にオフです。最近の接続もこのコンピューターにのみ保存され、クラウド同期や書き出した設定バンドルには含まれません。',
        'zh-CN': '密钥只留在这台电脑：只记住私钥路径，不读取、不复制私钥，SSH agent 转发始终关闭；最近连接只存在本机，不会进入云同步或导出的设置包。',
        'ko-KR': '키는 이 컴퓨터에만 남습니다. 개인 키의 경로만 저장하고 키를 읽거나 복사하지 않으며 SSH agent 전달은 항상 꺼져 있습니다. 최근 연결도 이 컴퓨터에만 저장되며 클라우드 동기화나 내보낸 설정 묶음에 포함되지 않습니다.',
        'es-ES': 'Las claves no salen de este equipo: solo se guarda la ruta de la clave privada, la clave nunca se lee ni se copia y el reenvío del agente SSH está siempre desactivado. Las conexiones recientes se quedan en este equipo y no forman parte de la sincronización en la nube ni de un paquete de ajustes exportado.',
        'fr-FR': 'Les clés restent sur cet ordinateur — seul le chemin de la clé privée est enregistré, la clé n’est jamais lue ni copiée et le transfert de l’agent SSH est toujours désactivé. Les connexions récentes restent sur cet ordinateur et ne font partie ni de la synchronisation cloud ni d’un paquet de réglages exporté.',
        'de-DE': 'Schlüssel bleiben auf diesem Computer: Gespeichert wird nur der Pfad des privaten Schlüssels, der Schlüssel wird nie gelesen oder kopiert, und die SSH-Agent-Weiterleitung ist immer aus. Die letzten Verbindungen bleiben auf diesem Computer und gehören weder zur Cloud-Synchronisierung noch zu einem exportierten Einstellungspaket.',
        'pt-BR': 'As chaves ficam neste computador: só o caminho da chave privada é salvo, a chave nunca é lida nem copiada e o encaminhamento do agente SSH fica sempre desligado. As conexões recentes ficam neste computador e não entram na sincronização na nuvem nem em um pacote de configurações exportado.',
        'ru-RU': 'Ключи остаются на этом компьютере: сохраняется только путь к закрытому ключу, сам ключ никогда не читается и не копируется, а перенаправление SSH agent всегда выключено. Недавние подключения тоже хранятся только здесь и не попадают ни в облачную синхронизацию, ни в экспортированный пакет настроек.',
        'vi-VN': 'Khóa chỉ ở lại máy này: chỉ lưu đường dẫn khóa riêng, khóa không bao giờ bị đọc hay sao chép và chuyển tiếp SSH agent luôn tắt. Các kết nối gần đây cũng chỉ lưu trên máy này, không nằm trong đồng bộ đám mây hay gói cài đặt được xuất.',
      },
      {
        'zh-TW': '開發 Navide 外掛：「設定 → Navide 市集 → 開發者」把流程串成五步，每一步都附指令：用範本建立、用開發者模式載入、驗證並打包、申請開發者、送審上架。開發套件還沒上 npm，指令改成直接從 GitHub Release plugin-packages-1.0.0 取得；連不上 Navide 市集時，市集頁也找得到「開發 Navide 外掛」。',
        'en-US': 'Build a Navide plugin: Settings → Navide Marketplace → Developer lays out five steps, each with its command: create from the template, load with Developer Mode, validate and package, apply as a developer, and submit for review. The developer packages are not on npm yet, so the commands now run them from the GitHub Release plugin-packages-1.0.0. The Marketplace page offers Build a Navide Plugin even when the Navide Marketplace cannot be reached.',
        'ja-JP': 'Navide プラグインを作る：「設定 → Navide マーケットプレイス → 開発者」に、テンプレートから作成、開発者モードで読み込み、検証とパッケージ化、開発者申請、審査への提出の 5 つの手順を、それぞれのコマンド付きで並べました。開発用パッケージはまだ npm にないため、コマンドは GitHub Release plugin-packages-1.0.0 から直接実行します。Navide マーケットプレイスにつながらないときも、マーケットプレイスのページに「Navide プラグインを作る」が表示されます。',
        'zh-CN': '开发 Navide 插件：“设置 → Navide 市场 → 开发者”把流程串成五步，每一步都附命令：用模板创建、用开发者模式加载、验证并打包、申请开发者、提交审核上架。开发套件还没上 npm，命令改为直接从 GitHub Release plugin-packages-1.0.0 获取；连不上 Navide 市场时，市场页也能找到“开发 Navide 插件”。',
        'ko-KR': 'Navide 플러그인 만들기: 설정 → Navide 마켓플레이스 → 개발자에 템플릿으로 만들기, Developer Mode로 불러오기, 검증과 패키징, 개발자 신청, 심사 제출의 다섯 단계를 각 명령과 함께 정리했습니다. 개발 패키지는 아직 npm에 없어서 명령이 GitHub Release plugin-packages-1.0.0에서 바로 실행합니다. Navide 마켓플레이스에 연결할 수 없을 때도 마켓플레이스 페이지에 Navide 플러그인 만들기가 표시됩니다.',
        'es-ES': 'Crear un complemento de Navide: Ajustes → Navide Marketplace → Desarrollador muestra cinco pasos, cada uno con su comando: crear desde la plantilla, cargar con el Modo de desarrollador, validar y empaquetar, solicitar ser desarrollador y enviar a revisión. Los paquetes de desarrollo aún no están en npm, así que los comandos los ejecutan desde la GitHub Release plugin-packages-1.0.0. La página del Marketplace ofrece Crear un complemento de Navide aunque no se pueda conectar con Navide Marketplace.',
        'fr-FR': 'Créer un plugin Navide — Réglages → Navide Marketplace → Développeur présente cinq étapes, chacune avec sa commande : créer depuis le modèle, charger avec le Mode développeur, valider et empaqueter, demander le statut de développeur et soumettre à l’examen. Les paquets de développement ne sont pas encore sur npm, donc les commandes les exécutent depuis la GitHub Release plugin-packages-1.0.0. La page du Marketplace propose Créer un plugin Navide même quand Navide Marketplace est injoignable.',
        'de-DE': 'Navide-Plug-in entwickeln: Einstellungen → Navide Marketplace → Entwickler zeigt fünf Schritte, jeweils mit Befehl: aus der Vorlage erstellen, mit dem Entwicklermodus laden, validieren und packen, als Entwickler bewerben und zur Prüfung einreichen. Die Entwicklerpakete sind noch nicht auf npm, daher führen die Befehle sie direkt aus dem GitHub Release plugin-packages-1.0.0 aus. Die Marketplace-Seite bietet Navide-Plug-in entwickeln auch an, wenn der Navide Marketplace nicht erreichbar ist.',
        'pt-BR': 'Criar um plug-in do Navide: Configurações → Navide Marketplace → Desenvolvedor mostra cinco passos, cada um com seu comando: criar a partir do modelo, carregar com o Modo de desenvolvedor, validar e empacotar, candidatar-se como desenvolvedor e enviar para revisão. Os pacotes de desenvolvimento ainda não estão no npm, então os comandos os executam direto da GitHub Release plugin-packages-1.0.0. A página do Marketplace oferece Criar um plug-in do Navide mesmo quando o Navide Marketplace está inacessível.',
        'ru-RU': 'Создать плагин Navide: в «Настройки → Navide Marketplace → Разработчик» собраны пять шагов, у каждого своя команда: создать из шаблона, загрузить через режим разработчика, проверить и упаковать, подать заявку разработчика и отправить на проверку. Пакетов для разработки пока нет в npm, поэтому команды запускают их прямо из GitHub Release plugin-packages-1.0.0. Страница Marketplace предлагает «Создать плагин Navide», даже когда Navide Marketplace недоступен.',
        'vi-VN': 'Tạo plugin Navide: Cài đặt → Navide Marketplace → Nhà phát triển trình bày năm bước, mỗi bước kèm lệnh: tạo từ mẫu, tải bằng Chế độ nhà phát triển, xác thực và đóng gói, đăng ký nhà phát triển và gửi duyệt. Các gói phát triển chưa có trên npm, nên các lệnh chạy chúng trực tiếp từ GitHub Release plugin-packages-1.0.0. Trang Marketplace vẫn hiện Tạo plugin Navide ngay cả khi không kết nối được Navide Marketplace.',
      },
    ],
  },
  {
    version: '0.2.46',
    title: {
      'zh-TW': '新分格不再卡在啟動提示、外掛畫面重啟後直接可用，聊天頻道支援自動代理',
      'en-US': 'New Panes No Longer Stall on Launch Prompts, Plugin Views Ready After a Restart and Automatic Proxies for Chat Channels',
      'ja-JP': '新しいペインが起動時のプロンプトで止まらなくなり、プラグイン画面は再起動後すぐ使え、チャットチャンネルは自動プロキシに対応',
      'zh-CN': '新分格不再卡在启动提示、插件画面重启后直接可用，聊天频道支持自动代理',
      'ko-KR': '새 패널이 시작 프롬프트에서 멈추지 않고, 플러그인 화면은 재시작 후 바로 사용 가능하며, 채팅 채널은 자동 프록시를 지원',
      'es-ES': 'Los paneles nuevos ya no se detienen en los avisos de inicio, las vistas de plugins funcionan tras reiniciar y los canales de chat admiten proxy automático',
      'fr-FR': 'Les nouveaux volets ne bloquent plus sur les invites de lancement, les vues des plugins sont prêtes après un redémarrage et les canaux de discussion prennent en charge le proxy automatique',
      'de-DE': 'Neue Bereiche bleiben nicht mehr an Startabfragen hängen, Plugin-Ansichten sind nach einem Neustart sofort bereit und Chat-Kanäle unterstützen automatische Proxys',
      'pt-BR': 'Novos painéis não travam mais em avisos de inicialização, visualizações de plugins prontas após reiniciar e proxy automático nos canais de chat',
      'ru-RU': 'Новые панели больше не застревают на запросах при запуске, окна плагинов готовы сразу после перезапуска, а чат-каналы поддерживают автоматический прокси',
      'vi-VN': 'Khung mới không còn kẹt ở lời nhắc khi khởi chạy, khung nhìn plugin sẵn sàng sau khi khởi động lại và kênh trò chuyện hỗ trợ proxy tự động',
    },
    highlights: [
      {
        'zh-TW': 'Claude 分格：新版 Claude Code 開新分格時，不會再停在「Adding a new directory」等你確認。Navide 只把它自己的技能資料夾記成信任，其他資料夾一律不碰；這是便利功能「claude.skills-trust」，寫入前會先備份，關掉功能就移除那筆紀錄。',
        'en-US': 'Claude panes: with newer Claude Code, a new Claude pane no longer stops on “Adding a new directory” before its first turn. Navide records only its own skills folder as trusted and no other folder. This is the convenience feature “claude.skills-trust”: the file is backed up first, and turning the feature off removes exactly that record.',
        'ja-JP': 'Claude ペイン：新しい Claude Code で新しいペインを開いても、最初のターンの前に「Adding a new directory」で止まらなくなりました。Navide が信頼済みとして記録するのは自身のスキルフォルダだけで、ほかのフォルダには触れません。これは便利機能「claude.skills-trust」で、書き込む前にファイルをバックアップし、機能をオフにするとその記録だけを削除します。',
        'zh-CN': 'Claude 分格：新版 Claude Code 打开新分格时，不会再停在“Adding a new directory”等你确认。Navide 只把它自己的技能文件夹记为信任，其他文件夹一律不碰；这是便利功能“claude.skills-trust”，写入前会先备份，关闭功能就移除那条记录。',
        'ko-KR': 'Claude 패널: 새 버전 Claude Code에서 새 패널을 열어도 첫 턴 전에 “Adding a new directory”에서 멈추지 않습니다. Navide는 자체 스킬 폴더만 신뢰함으로 기록하며 다른 폴더는 건드리지 않습니다. 이는 편의 기능 “claude.skills-trust”로, 쓰기 전에 파일을 백업하고 기능을 끄면 그 기록만 삭제합니다.',
        'es-ES': 'Paneles de Claude: con las versiones nuevas de Claude Code, un panel nuevo ya no se detiene en «Adding a new directory» antes de su primer turno. Navide marca como de confianza solo su propia carpeta de skills y ninguna otra. Es la función de comodidad «claude.skills-trust»: primero se hace una copia del archivo y, al desactivarla, se elimina exactamente ese registro.',
        'fr-FR': 'Volets Claude : avec les versions récentes de Claude Code, un nouveau volet ne s’arrête plus sur « Adding a new directory » avant son premier tour. Navide n’enregistre comme approuvé que son propre dossier de skills, aucun autre. C’est la fonction de confort « claude.skills-trust » : le fichier est d’abord sauvegardé, et désactiver la fonction retire exactement cet enregistrement.',
        'de-DE': 'Claude-Bereiche: Mit neueren Claude-Code-Versionen bleibt ein neuer Bereich vor seinem ersten Zug nicht mehr bei „Adding a new directory“ stehen. Navide trägt nur seinen eigenen Skills-Ordner als vertrauenswürdig ein, keinen anderen. Das ist die Komfortfunktion „claude.skills-trust“: Die Datei wird vorher gesichert, und das Ausschalten entfernt genau diesen Eintrag.',
        'pt-BR': 'Painéis do Claude: com versões novas do Claude Code, um painel novo não para mais em “Adding a new directory” antes do primeiro turno. O Navide marca como confiável apenas a própria pasta de skills, nenhuma outra. É o recurso de conveniência “claude.skills-trust”: o arquivo é copiado antes, e desligar o recurso remove exatamente esse registro.',
        'ru-RU': 'Панели Claude: в новых версиях Claude Code новая панель больше не останавливается на «Adding a new directory» перед первым ходом. Navide отмечает доверенной только собственную папку навыков и никакую другую. Это удобная функция «claude.skills-trust»: файл сначала копируется, а при её выключении удаляется ровно эта запись.',
        'vi-VN': 'Khung Claude: với Claude Code bản mới, khung mới không còn dừng ở “Adding a new directory” trước lượt đầu tiên. Navide chỉ ghi nhận thư mục skills của chính nó là tin cậy, không thư mục nào khác. Đây là tính năng tiện ích “claude.skills-trust”: tệp được sao lưu trước, và tắt tính năng sẽ xóa đúng bản ghi đó.',
      },
      {
        'zh-TW': '開新分格：Navide 打任務前會先讀分格的第一個畫面。只有許可清單上的啟動提示會自動回答，其他提示都留給你；任務會等提示處理完才打進去，不會再被打進對話框，cli_open_agent 也會回報 kickoff「blocked-by-prompt」。開在其他 workspace 的分格同樣適用。',
        'en-US': 'New panes: Navide now reads a new pane’s first screen before typing its task. It answers a launch prompt only when the prompt is on its allowlist and leaves every other prompt to you. The task waits until the prompt is gone instead of being typed into it, and cli_open_agent reports kickoff “blocked-by-prompt”. Panes opened in another workspace get the same check.',
        'ja-JP': '新しいペイン：Navide はタスクを入力する前に、新しいペインの最初の画面を読むようになりました。起動時のプロンプトに自動で答えるのは許可リストにあるものだけで、それ以外はすべてあなたに任せます。タスクはプロンプトに入力されず、プロンプトが消えるまで待ち、cli_open_agent は kickoff「blocked-by-prompt」を返します。別のワークスペースで開いたペインにも同じ確認が入ります。',
        'zh-CN': '打开新分格：Navide 输入任务前会先读分格的第一个画面。只有许可清单上的启动提示会自动回答，其他提示都留给你；任务会等提示处理完才输入，不会再被打进对话框，cli_open_agent 也会返回 kickoff“blocked-by-prompt”。打开在其他 workspace 的分格同样适用。',
        'ko-KR': '새 패널: Navide가 작업을 입력하기 전에 새 패널의 첫 화면을 먼저 읽습니다. 허용 목록에 있는 시작 프롬프트에만 자동으로 답하고 나머지는 모두 사용자에게 맡깁니다. 작업은 프롬프트에 입력되지 않고 프롬프트가 사라질 때까지 기다리며, cli_open_agent는 kickoff “blocked-by-prompt”를 반환합니다. 다른 워크스페이스에서 연 패널도 같은 확인을 거칩니다.',
        'es-ES': 'Paneles nuevos: Navide lee ahora la primera pantalla de un panel nuevo antes de escribir su tarea. Solo responde a un aviso de inicio si está en su lista de permitidos y deja cualquier otro en tus manos. La tarea espera a que el aviso desaparezca en vez de escribirse en él, y cli_open_agent informa kickoff «blocked-by-prompt». Los paneles abiertos en otro workspace pasan por la misma comprobación.',
        'fr-FR': 'Nouveaux volets : Navide lit désormais le premier écran d’un nouveau volet avant de saisir sa tâche. Il ne répond à une invite de lancement que si elle figure sur sa liste autorisée et vous laisse toutes les autres. La tâche attend que l’invite disparaisse au lieu d’y être saisie, et cli_open_agent renvoie kickoff « blocked-by-prompt ». Les volets ouverts dans un autre workspace passent par la même vérification.',
        'de-DE': 'Neue Bereiche: Navide liest jetzt den ersten Bildschirm eines neuen Bereichs, bevor es die Aufgabe eintippt. Eine Startabfrage beantwortet es nur, wenn sie auf der Zulassungsliste steht, alle anderen überlässt es Ihnen. Die Aufgabe wartet, bis die Abfrage verschwunden ist, statt hineingetippt zu werden, und cli_open_agent meldet kickoff „blocked-by-prompt“. In einem anderen Workspace geöffnete Bereiche durchlaufen dieselbe Prüfung.',
        'pt-BR': 'Novos painéis: o Navide agora lê a primeira tela de um painel novo antes de digitar a tarefa. Ele só responde a um aviso de inicialização que esteja na lista de permitidos e deixa todos os outros para você. A tarefa espera o aviso sumir em vez de ser digitada nele, e o cli_open_agent informa kickoff “blocked-by-prompt”. Painéis abertos em outro workspace passam pela mesma verificação.',
        'ru-RU': 'Новые панели: перед вводом задачи Navide теперь читает первый экран новой панели. Он сам отвечает на запрос при запуске, только если тот есть в списке разрешённых, а все остальные оставляет вам. Задача ждёт, пока запрос не исчезнет, а не вводится в него, и cli_open_agent сообщает kickoff «blocked-by-prompt». Панели, открытые в другом workspace, проходят ту же проверку.',
        'vi-VN': 'Khung mới: Navide giờ đọc màn hình đầu tiên của khung mới trước khi gõ nhiệm vụ. Nó chỉ tự trả lời lời nhắc khởi chạy có trong danh sách cho phép, mọi lời nhắc khác để bạn xử lý. Nhiệm vụ chờ đến khi lời nhắc biến mất thay vì bị gõ vào đó, và cli_open_agent báo kickoff “blocked-by-prompt”. Khung mở trong workspace khác cũng được kiểm tra như vậy.',
      },
      {
        'zh-TW': '信任對話框：CLI 啟動時詢問是否信任資料夾，Navide 只在對話框寫的正好是這個分格自己的 workspace 時才代你確認；上層資料夾、子資料夾、其他資料夾或沒寫資料夾的，都留給你決定。',
        'en-US': 'Trust dialogs: when a CLI asks at launch whether to trust a folder, Navide confirms it for you only when the dialog names exactly the pane’s own workspace. A parent folder, a folder inside it, any other folder or a dialog that names none is left to you.',
        'ja-JP': '信頼ダイアログ：CLI の起動時にフォルダを信頼するか尋ねられたとき、Navide が代わりに確認するのは、ダイアログがペイン自身のワークスペースそのものを示している場合だけです。親フォルダ、その中のフォルダ、ほかのフォルダ、またはフォルダを示さないダイアログはあなたに任せます。',
        'zh-CN': '信任对话框：CLI 启动时询问是否信任文件夹，Navide 只在对话框写的正好是这个分格自己的 workspace 时才替你确认；上层文件夹、子文件夹、其他文件夹或没写文件夹的，都留给你决定。',
        'ko-KR': '신뢰 대화상자: CLI가 시작할 때 폴더를 신뢰할지 물으면, Navide는 대화상자가 정확히 그 패널 자신의 워크스페이스를 가리킬 때만 대신 확인합니다. 상위 폴더, 그 안의 폴더, 다른 폴더 또는 폴더를 밝히지 않는 대화상자는 사용자에게 맡깁니다.',
        'es-ES': 'Diálogos de confianza: cuando una CLI pregunta al iniciarse si confiar en una carpeta, Navide solo lo confirma por ti si el diálogo nombra exactamente el workspace del propio panel. Una carpeta superior, una carpeta dentro de él, cualquier otra carpeta o un diálogo que no nombre ninguna quedan en tus manos.',
        'fr-FR': 'Dialogues de confiance : quand une CLI demande au lancement s’il faut faire confiance à un dossier, Navide ne confirme à votre place que si le dialogue nomme exactement le workspace du volet. Un dossier parent, un dossier à l’intérieur, tout autre dossier ou un dialogue qui n’en nomme aucun vous est laissé.',
        'de-DE': 'Vertrauensdialoge: Fragt eine CLI beim Start, ob einem Ordner vertraut werden soll, bestätigt Navide das nur dann für Sie, wenn der Dialog genau den eigenen Workspace des Bereichs nennt. Ein übergeordneter Ordner, ein Ordner darin, jeder andere Ordner oder ein Dialog ohne Ordnerangabe bleibt Ihnen überlassen.',
        'pt-BR': 'Diálogos de confiança: quando uma CLI pergunta ao iniciar se deve confiar em uma pasta, o Navide só confirma por você se o diálogo citar exatamente o workspace do próprio painel. Uma pasta acima, uma pasta dentro dele, qualquer outra pasta ou um diálogo que não cite nenhuma fica com você.',
        'ru-RU': 'Диалоги доверия: когда CLI при запуске спрашивает, доверять ли папке, Navide подтверждает это за вас, только если диалог называет ровно workspace самой панели. Родительская папка, папка внутри него, любая другая папка или диалог без папки остаются на ваше усмотрение.',
        'vi-VN': 'Hộp thoại tin cậy: khi CLI hỏi lúc khởi chạy có tin cậy một thư mục không, Navide chỉ xác nhận thay bạn khi hộp thoại nêu đúng workspace của chính khung đó. Thư mục cha, thư mục bên trong, thư mục khác hoặc hộp thoại không nêu thư mục nào đều để bạn quyết định.',
      },
      {
        'zh-TW': '外掛畫面：Navide 啟動時還原的 Git 分格等外掛畫面，不會再顯示「backend not connected」要重開才好；後端還沒起來前發出的呼叫，會等後端就緒再送出（最多等 60 秒）。',
        'en-US': 'Plugin views: a plugin view restored when Navide starts, such as the Git pane, no longer shows “backend not connected” until reopened. A call made before the backend is up now waits for it and is sent once it is ready (for up to 60 seconds).',
        'ja-JP': 'プラグイン画面：Navide の起動時に復元される Git ペインなどのプラグイン画面が、開き直すまで「backend not connected」と表示されることはなくなりました。バックエンドの起動前に出された呼び出しは、準備ができるまで待ってから送られます（最大 60 秒）。',
        'zh-CN': '插件画面：Navide 启动时还原的 Git 分格等插件画面，不会再显示“backend not connected”要重开才好；后端还没起来前发出的调用，会等后端就绪再发送（最多等 60 秒）。',
        'ko-KR': '플러그인 화면: Navide 시작 시 복원되는 Git 패널 같은 플러그인 화면이 다시 열 때까지 “backend not connected”를 표시하지 않습니다. 백엔드가 뜨기 전에 보낸 호출은 준비될 때까지 기다렸다가 전송됩니다(최대 60초).',
        'es-ES': 'Vistas de plugins: una vista de plugin restaurada al iniciar Navide, como el panel de Git, ya no muestra «backend not connected» hasta volver a abrirla. Una llamada hecha antes de que el backend esté listo ahora lo espera y se envía cuando lo está (hasta 60 segundos).',
        'fr-FR': 'Vues des plugins : une vue de plugin restaurée au démarrage de Navide, comme le volet Git, n’affiche plus « backend not connected » jusqu’à sa réouverture. Un appel fait avant que le backend soit prêt l’attend désormais et part dès qu’il l’est (jusqu’à 60 secondes).',
        'de-DE': 'Plugin-Ansichten: Eine beim Start von Navide wiederhergestellte Plugin-Ansicht wie der Git-Bereich zeigt nicht mehr bis zum erneuten Öffnen „backend not connected“. Ein Aufruf vor dem Start des Backends wartet jetzt darauf und wird gesendet, sobald es bereit ist (bis zu 60 Sekunden).',
        'pt-BR': 'Visualizações de plugins: uma visualização de plugin restaurada ao iniciar o Navide, como o painel do Git, não mostra mais “backend not connected” até ser reaberta. Uma chamada feita antes de o backend subir agora espera por ele e é enviada quando estiver pronto (até 60 segundos).',
        'ru-RU': 'Окна плагинов: окно плагина, восстановленное при запуске Navide, например панель Git, больше не показывает «backend not connected» до повторного открытия. Вызов, сделанный до запуска бэкенда, теперь ждёт его и отправляется, когда тот готов (до 60 секунд).',
        'vi-VN': 'Khung nhìn plugin: khung plugin được khôi phục khi Navide khởi động, như khung Git, không còn hiện “backend not connected” cho đến khi mở lại. Lệnh gọi trước khi backend sẵn sàng giờ sẽ chờ và được gửi khi backend sẵn sàng (tối đa 60 giây).',
      },
      {
        'zh-TW': '提示框：清掉輸入框內容時跳出的提示，「還原」和「複製」按鈕改成並排在訊息下方，ℹ 圖示也只出現一次。',
        'en-US': 'Toasts: on the toast for a prompt Navide cleared from an input box, the Restore and Copy buttons now sit side by side under the message, and the ℹ icon shows once instead of twice.',
        'ja-JP': '通知：入力欄から消したプロンプトについての通知で、「復元」と「コピー」のボタンがメッセージの下に横並びになり、ℹ アイコンも 2 回ではなく 1 回だけ表示されます。',
        'zh-CN': '提示框：清空输入框内容时弹出的提示，“还原”和“复制”按钮改为并排在消息下方，ℹ 图标也只出现一次。',
        'ko-KR': '알림: 입력 상자에서 지운 프롬프트에 대한 알림에서 “복원”과 “복사” 버튼이 메시지 아래에 나란히 놓이고, ℹ 아이콘도 두 번이 아니라 한 번만 표시됩니다.',
        'es-ES': 'Avisos: en el aviso de un prompt que Navide borró de un cuadro de entrada, los botones Restaurar y Copiar están ahora uno al lado del otro bajo el mensaje, y el icono ℹ aparece una vez en lugar de dos.',
        'fr-FR': 'Notifications : sur la notification d’une invite que Navide a effacée d’une zone de saisie, les boutons Restaurer et Copier sont désormais côte à côte sous le message, et l’icône ℹ n’apparaît qu’une fois au lieu de deux.',
        'de-DE': 'Hinweise: Beim Hinweis zu einem Prompt, den Navide aus einem Eingabefeld gelöscht hat, stehen die Schaltflächen Wiederherstellen und Kopieren jetzt nebeneinander unter der Meldung, und das ℹ-Symbol erscheint einmal statt zweimal.',
        'pt-BR': 'Avisos: no aviso de um prompt que o Navide apagou de uma caixa de entrada, os botões Restaurar e Copiar agora ficam lado a lado sob a mensagem, e o ícone ℹ aparece uma vez em vez de duas.',
        'ru-RU': 'Уведомления: в уведомлении о запросе, который Navide стёр из поля ввода, кнопки «Восстановить» и «Копировать» теперь стоят рядом под сообщением, а значок ℹ показывается один раз, а не два.',
        'vi-VN': 'Thông báo: trong thông báo về lời nhắc mà Navide đã xóa khỏi ô nhập, nút Khôi phục và Sao chép giờ nằm cạnh nhau dưới nội dung, và biểu tượng ℹ chỉ hiện một lần thay vì hai.',
      },
      {
        'zh-TW': '介面縮放：以 125% 等縮放重啟 Navide 後，左側欄的 Plans、Git、Browser 不會再顯示成 100%；縮放時還在載入的視窗或外掛畫面，載入後也會跟著之後的每次調整。',
        'en-US': 'Interface scale: after restarting Navide at a scale such as 125%, the left-sidebar views (Plans, Git, Browser) no longer show at 100%. A window or plugin view still loading when you change the scale picks it up once loaded and follows every later change.',
        'ja-JP': 'インターフェースの拡大率：125% などで Navide を再起動したあと、左サイドバーの Plans、Git、Browser が 100% で表示されることはなくなりました。拡大率を変えたときにまだ読み込み中だったウィンドウやプラグイン画面も、読み込み後に反映され、その後の変更にも追従します。',
        'zh-CN': '界面缩放：以 125% 等缩放重启 Navide 后，左侧栏的 Plans、Git、Browser 不会再显示成 100%；缩放时还在加载的窗口或插件画面，加载后也会跟随之后的每次调整。',
        'ko-KR': '인터페이스 배율: 125% 같은 배율로 Navide를 재시작한 뒤 왼쪽 사이드바의 Plans, Git, Browser가 더 이상 100%로 표시되지 않습니다. 배율을 바꿀 때 아직 로드 중이던 창이나 플러그인 화면도 로드된 뒤 반영되고 이후의 모든 변경을 따릅니다.',
        'es-ES': 'Escala de la interfaz: tras reiniciar Navide con una escala como 125 %, las vistas de la barra lateral izquierda (Plans, Git, Browser) ya no se muestran al 100 %. Una ventana o vista de plugin que aún cargaba al cambiar la escala la aplica al cargar y sigue cada cambio posterior.',
        'fr-FR': 'Échelle de l’interface : après un redémarrage de Navide à une échelle comme 125 %, les vues de la barre latérale gauche (Plans, Git, Browser) ne s’affichent plus à 100 %. Une fenêtre ou une vue de plugin encore en chargement lors du changement d’échelle l’applique une fois chargée et suit chaque changement ultérieur.',
        'de-DE': 'Oberflächenskalierung: Nach einem Neustart von Navide mit einer Skalierung wie 125 % werden die Ansichten der linken Seitenleiste (Plans, Git, Browser) nicht mehr mit 100 % angezeigt. Ein Fenster oder eine Plugin-Ansicht, die beim Ändern der Skalierung noch lud, übernimmt sie nach dem Laden und folgt jeder späteren Änderung.',
        'pt-BR': 'Escala da interface: depois de reiniciar o Navide em uma escala como 125%, as visualizações da barra lateral esquerda (Plans, Git, Browser) não aparecem mais em 100%. Uma janela ou visualização de plugin que ainda carregava quando você mudou a escala a aplica ao carregar e acompanha cada mudança seguinte.',
        'ru-RU': 'Масштаб интерфейса: после перезапуска Navide с масштабом, например, 125 % окна левой боковой панели (Plans, Git, Browser) больше не показываются в 100 %. Окно или окно плагина, которое ещё загружалось при смене масштаба, применяет его после загрузки и следует всем дальнейшим изменениям.',
        'vi-VN': 'Tỷ lệ giao diện: sau khi khởi động lại Navide ở tỷ lệ như 125%, các khung bên thanh trái (Plans, Git, Browser) không còn hiển thị ở 100%. Cửa sổ hoặc khung plugin còn đang tải khi bạn đổi tỷ lệ sẽ áp dụng sau khi tải xong và theo mọi thay đổi sau đó.',
      },
      {
        'zh-TW': 'CLI 健康檢查：在 Windows 和 Linux 上，選擇版本的說明不再提到 macOS 安全性，而是依 Navide 實際執行的平台顯示，11 種語言都已更新。',
        'en-US': 'CLI health check: on Windows and Linux, the notes on choosing a version no longer talk about macOS security; they name the platform Navide runs on, in all 11 languages.',
        'ja-JP': 'CLI ヘルスチェック：Windows と Linux では、バージョン選択の説明が macOS のセキュリティに触れることはなくなり、Navide が実際に動いているプラットフォームを示します。11 言語すべてで更新済みです。',
        'zh-CN': 'CLI 健康检查：在 Windows 和 Linux 上，选择版本的说明不再提到 macOS 安全性，而是依 Navide 实际运行的平台显示，11 种语言都已更新。',
        'ko-KR': 'CLI 상태 점검: Windows와 Linux에서 버전 선택 안내가 더 이상 macOS 보안을 언급하지 않고, Navide가 실제로 실행 중인 플랫폼을 표시합니다. 11개 언어 모두 반영되었습니다.',
        'es-ES': 'Comprobación de CLI: en Windows y Linux, las notas sobre elegir una versión ya no hablan de la seguridad de macOS; nombran la plataforma en la que se ejecuta Navide, en los 11 idiomas.',
        'fr-FR': 'Vérification des CLI : sous Windows et Linux, les notes sur le choix d’une version ne parlent plus de la sécurité de macOS ; elles nomment la plateforme sur laquelle Navide tourne, dans les 11 langues.',
        'de-DE': 'CLI-Prüfung: Unter Windows und Linux sprechen die Hinweise zur Versionswahl nicht mehr von der macOS-Sicherheit, sondern nennen die Plattform, auf der Navide läuft, in allen 11 Sprachen.',
        'pt-BR': 'Verificação das CLIs: no Windows e no Linux, as notas sobre escolher uma versão não falam mais da segurança do macOS; elas citam a plataforma em que o Navide roda, nos 11 idiomas.',
        'ru-RU': 'Проверка CLI: в Windows и Linux подсказки о выборе версии больше не говорят о безопасности macOS, а называют платформу, на которой работает Navide, на всех 11 языках.',
        'vi-VN': 'Kiểm tra CLI: trên Windows và Linux, ghi chú về chọn phiên bản không còn nói về bảo mật macOS mà nêu đúng nền tảng Navide đang chạy, ở cả 11 ngôn ngữ.',
      },
      {
        'zh-TW': '聊天頻道：Telegram 等頻道會依系統的 PAC 設定檔或自動代理偵測（WPAD）選擇代理；在只能透過這類代理上網的環境，不會再直連失敗。HTTP(S)_PROXY、NO_PROXY 與手動設定的系統代理照舊優先。',
        'en-US': 'Chat channels: Telegram and the other channels now follow a proxy auto-configuration (PAC) file or automatic proxy discovery (WPAD), so on a network that only works through one they no longer connect directly and fail. HTTP(S)_PROXY, NO_PROXY and a manual system proxy keep their priority.',
        'ja-JP': 'チャットチャンネル：Telegram などのチャンネルが、プロキシ自動設定（PAC）ファイルやプロキシの自動検出（WPAD）に従うようになりました。そうしたプロキシ経由でしかつながらないネットワークでも、直接接続して失敗することはありません。HTTP(S)_PROXY、NO_PROXY、手動のシステムプロキシは引き続き優先されます。',
        'zh-CN': '聊天频道：Telegram 等频道会依系统的 PAC 配置文件或自动代理检测（WPAD）选择代理；在只能通过这类代理上网的环境，不会再直连失败。HTTP(S)_PROXY、NO_PROXY 与手动设置的系统代理照旧优先。',
        'ko-KR': '채팅 채널: Telegram 등 채널이 프록시 자동 구성(PAC) 파일이나 자동 프록시 검색(WPAD)을 따릅니다. 이런 프록시를 거쳐야만 연결되는 네트워크에서도 더 이상 직접 연결하다 실패하지 않습니다. HTTP(S)_PROXY, NO_PROXY, 수동 시스템 프록시는 계속 우선합니다.',
        'es-ES': 'Canales de chat: Telegram y los demás canales siguen ahora un archivo de configuración automática de proxy (PAC) o la detección automática de proxy (WPAD), así que en una red que solo funciona a través de uno ya no se conectan directamente y fallan. HTTP(S)_PROXY, NO_PROXY y un proxy del sistema manual mantienen su prioridad.',
        'fr-FR': 'Canaux de discussion : Telegram et les autres canaux suivent désormais un fichier de configuration automatique du proxy (PAC) ou la détection automatique du proxy (WPAD) ; sur un réseau qui ne fonctionne qu’à travers l’un d’eux, ils ne tentent plus une connexion directe vouée à l’échec. HTTP(S)_PROXY, NO_PROXY et un proxy système manuel gardent leur priorité.',
        'de-DE': 'Chat-Kanäle: Telegram und die anderen Kanäle folgen jetzt einer Proxy-Autokonfigurationsdatei (PAC) oder der automatischen Proxy-Erkennung (WPAD). In einem Netz, das nur darüber funktioniert, verbinden sie sich nicht mehr direkt und scheitern. HTTP(S)_PROXY, NO_PROXY und ein manueller Systemproxy behalten ihren Vorrang.',
        'pt-BR': 'Canais de chat: o Telegram e os outros canais agora seguem um arquivo de configuração automática de proxy (PAC) ou a detecção automática de proxy (WPAD), então numa rede que só funciona por meio de um deles não tentam mais conexão direta e falham. HTTP(S)_PROXY, NO_PROXY e um proxy do sistema manual mantêm a prioridade.',
        'ru-RU': 'Чат-каналы: Telegram и другие каналы теперь следуют файлу автоконфигурации прокси (PAC) или автоматическому обнаружению прокси (WPAD), поэтому в сети, работающей только через такой прокси, они больше не подключаются напрямую с ошибкой. HTTP(S)_PROXY, NO_PROXY и вручную заданный системный прокси сохраняют приоритет.',
        'vi-VN': 'Kênh trò chuyện: Telegram và các kênh khác giờ tuân theo tệp tự cấu hình proxy (PAC) hoặc tự phát hiện proxy (WPAD), nên trên mạng chỉ hoạt động qua proxy đó, chúng không còn kết nối trực tiếp rồi thất bại. HTTP(S)_PROXY, NO_PROXY và proxy hệ thống đặt thủ công vẫn được ưu tiên.',
      },
      {
        'zh-TW': '外部 MCP 工具：外部 MCP 客戶端呼叫 browser_open 等外掛工具時，只要 workspace 已經開在 Navide 視窗裡，即使還沒有任何分格也能使用，不會再被拒絕。',
        'en-US': 'External MCP tools: an external MCP client can now call a plugin tool such as browser_open for a workspace open in a Navide window even when that workspace has no pane yet, instead of being refused.',
        'ja-JP': '外部 MCP ツール：外部の MCP クライアントが browser_open などのプラグインツールを呼び出すとき、ワークスペースが Navide のウィンドウで開いていれば、まだペインがなくても拒否されずに使えるようになりました。',
        'zh-CN': '外部 MCP 工具：外部 MCP 客户端调用 browser_open 等插件工具时，只要 workspace 已经在 Navide 窗口里打开，即使还没有任何分格也能使用，不会再被拒绝。',
        'ko-KR': '외부 MCP 도구: 외부 MCP 클라이언트가 browser_open 같은 플러그인 도구를 호출할 때, 워크스페이스가 Navide 창에 열려 있으면 아직 패널이 없어도 거부되지 않고 사용할 수 있습니다.',
        'es-ES': 'Herramientas MCP externas: un cliente MCP externo puede llamar ahora a una herramienta de plugin como browser_open para un workspace abierto en una ventana de Navide aunque aún no tenga ningún panel, en vez de recibir un rechazo.',
        'fr-FR': 'Outils MCP externes : un client MCP externe peut désormais appeler un outil de plugin comme browser_open pour un workspace ouvert dans une fenêtre Navide même s’il n’a encore aucun volet, au lieu d’être refusé.',
        'de-DE': 'Externe MCP-Werkzeuge: Ein externer MCP-Client kann jetzt ein Plugin-Werkzeug wie browser_open für einen Workspace aufrufen, der in einem Navide-Fenster geöffnet ist, auch wenn er noch keinen Bereich hat, statt abgewiesen zu werden.',
        'pt-BR': 'Ferramentas MCP externas: um cliente MCP externo agora pode chamar uma ferramenta de plugin como browser_open para um workspace aberto numa janela do Navide mesmo que ele ainda não tenha nenhum painel, em vez de ser recusado.',
        'ru-RU': 'Внешние инструменты MCP: внешний MCP-клиент теперь может вызвать инструмент плагина, например browser_open, для workspace, открытого в окне Navide, даже если в нём ещё нет ни одной панели, и не получает отказ.',
        'vi-VN': 'Công cụ MCP bên ngoài: máy khách MCP bên ngoài giờ có thể gọi công cụ plugin như browser_open cho một workspace đang mở trong cửa sổ Navide dù workspace đó chưa có khung nào, thay vì bị từ chối.',
      },
      {
        'zh-TW': '已知限制：中斷後用提示框的「還原」放回 Claude Code 輸入框的內容，如果某個換行剛好落在輸入框右邊界，還原時那裡會變成空白、少一個換行。「還原」不會自動按 Enter，送出多行內容前請先檢查。',
        'en-US': 'Known limit: when Restore puts back a prompt an interrupt cleared from a Claude Code input box, a line break typed exactly where a row reaches the box’s right edge comes back as a space, so one line break can be missing. Restore never presses Enter; check a restored multi-line prompt before sending it.',
        'ja-JP': '既知の制限：中断で Claude Code の入力欄から消えたプロンプトを「復元」で戻すとき、行が入力欄の右端にちょうど届いた位置で入れた改行は空白に戻るため、改行が 1 つ欠けることがあります。「復元」が Enter を押すことはないので、複数行のプロンプトは送信前に確認してください。',
        'zh-CN': '已知限制：中断后用提示框的“还原”放回 Claude Code 输入框的内容，如果某个换行刚好落在输入框右边界，还原时那里会变成空格、少一个换行。“还原”不会自动按 Enter，发送多行内容前请先检查。',
        'ko-KR': '알려진 제한: 중단으로 Claude Code 입력 상자에서 지워진 프롬프트를 “복원”으로 되돌릴 때, 줄이 입력 상자 오른쪽 끝에 딱 닿은 위치에 넣은 줄바꿈은 공백으로 돌아와 줄바꿈이 하나 빠질 수 있습니다. “복원”은 Enter를 누르지 않으니 여러 줄 프롬프트는 보내기 전에 확인하세요.',
        'es-ES': 'Limitación conocida: cuando Restaurar devuelve un prompt que una interrupción borró de un cuadro de entrada de Claude Code, un salto de línea escrito justo donde una fila llega al borde derecho del cuadro vuelve como un espacio, así que puede faltar un salto de línea. Restaurar nunca pulsa Intro; revisa un prompt de varias líneas restaurado antes de enviarlo.',
        'fr-FR': 'Limite connue : quand Restaurer remet une invite qu’une interruption a effacée d’une zone de saisie Claude Code, un saut de ligne tapé exactement là où une ligne atteint le bord droit de la zone revient sous forme d’espace, si bien qu’un saut de ligne peut manquer. Restaurer n’appuie jamais sur Entrée ; vérifiez une invite multiligne restaurée avant de l’envoyer.',
        'de-DE': 'Bekannte Einschränkung: Wenn Wiederherstellen einen Prompt zurückholt, den eine Unterbrechung aus einem Claude-Code-Eingabefeld gelöscht hat, kommt ein Zeilenumbruch genau dort, wo eine Zeile den rechten Rand des Felds erreicht, als Leerzeichen zurück, sodass ein Zeilenumbruch fehlen kann. Wiederherstellen drückt nie die Eingabetaste; prüfen Sie einen wiederhergestellten mehrzeiligen Prompt vor dem Senden.',
        'pt-BR': 'Limitação conhecida: quando Restaurar devolve um prompt que uma interrupção apagou de uma caixa de entrada do Claude Code, uma quebra de linha digitada exatamente onde uma linha alcança a borda direita da caixa volta como espaço, então pode faltar uma quebra de linha. Restaurar nunca pressiona Enter; confira um prompt de várias linhas restaurado antes de enviá-lo.',
        'ru-RU': 'Известное ограничение: когда «Восстановить» возвращает запрос, который прерывание стёрло из поля ввода Claude Code, перенос строки, введённый ровно там, где строка доходит до правого края поля, возвращается пробелом, поэтому один перенос может пропасть. «Восстановить» никогда не нажимает Enter; проверьте восстановленный многострочный запрос перед отправкой.',
        'vi-VN': 'Giới hạn đã biết: khi Khôi phục đưa lại lời nhắc mà một lần ngắt đã xóa khỏi ô nhập của Claude Code, dấu xuống dòng gõ đúng chỗ một hàng chạm mép phải ô nhập sẽ trở lại thành dấu cách, nên có thể thiếu một lần xuống dòng. Khôi phục không bao giờ nhấn Enter; hãy kiểm tra lời nhắc nhiều dòng đã khôi phục trước khi gửi.',
      },
    ],
  },
  {
    version: '0.2.45',
    title: {
      'zh-TW': 'Electron 45、官方外掛跟著 Marketplace 更新，訊息不再漏送或重送',
      'en-US': 'Electron 45, Official Plugins That Follow the Marketplace and Messages That Are Neither Lost Nor Sent Twice',
      'ja-JP': 'Electron 45、公式プラグインが Marketplace に合わせて更新、メッセージの取りこぼしと二重送信を解消',
      'zh-CN': 'Electron 45、官方插件跟随 Marketplace 更新，消息不再漏发或重发',
      'ko-KR': 'Electron 45, Marketplace를 따라 업데이트되는 공식 플러그인, 빠지거나 두 번 가지 않는 메시지',
      'es-ES': 'Electron 45, plugins oficiales que siguen al Marketplace y mensajes que ni se pierden ni se envían dos veces',
      'fr-FR': 'Electron 45, plugins officiels qui suivent le Marketplace et messages ni perdus ni envoyés deux fois',
      'de-DE': 'Electron 45, offizielle Plugins, die dem Marketplace folgen, und Nachrichten, die weder verloren gehen noch doppelt ankommen',
      'pt-BR': 'Electron 45, plugins oficiais que seguem o Marketplace e mensagens que não se perdem nem são enviadas duas vezes',
      'ru-RU': 'Electron 45, официальные плагины обновляются вслед за Marketplace, а сообщения не теряются и не отправляются дважды',
      'vi-VN': 'Electron 45, plugin chính thức cập nhật theo Marketplace và tin nhắn không bị mất hay gửi hai lần',
    },
    highlights: [
      {
        'zh-TW': 'Electron 45：App 從 Electron 44.10.1 升到 45.4.1（Chromium 156、Node 24.22）。螢幕擷取照舊只給主視窗本身使用，外掛畫面仍然拒絕。',
        'en-US': 'Electron 45: the app now runs on Electron 45.4.1 (Chromium 156, Node 24.22) instead of 44.10.1. Screen capture keeps its rule: only a main window may use it, and plugin views still refuse it.',
        'ja-JP': 'Electron 45：アプリは Electron 44.10.1 から 45.4.1（Chromium 156、Node 24.22）になりました。画面キャプチャはこれまでどおりメインウィンドウだけが使え、プラグインの画面では引き続き拒否されます。',
        'zh-CN': 'Electron 45：App 从 Electron 44.10.1 升到 45.4.1（Chromium 156、Node 24.22）。屏幕捕获照旧只给主窗口本身使用，插件画面仍然拒绝。',
        'ko-KR': 'Electron 45: 앱이 Electron 44.10.1에서 45.4.1(Chromium 156, Node 24.22)로 올라갔습니다. 화면 캡처는 이전처럼 메인 창만 사용할 수 있고, 플러그인 화면에서는 여전히 거부됩니다.',
        'es-ES': 'Electron 45: la app funciona ahora con Electron 45.4.1 (Chromium 156, Node 24.22) en vez de 44.10.1. La captura de pantalla mantiene su regla: solo una ventana principal puede usarla, y las vistas de plugins la siguen rechazando.',
        'fr-FR': 'Electron 45 : l’app tourne désormais sur Electron 45.4.1 (Chromium 156, Node 24.22) au lieu de 44.10.1. La capture d’écran garde sa règle : seule une fenêtre principale peut l’utiliser, et les vues des plugins la refusent toujours.',
        'de-DE': 'Electron 45: Die App läuft jetzt auf Electron 45.4.1 (Chromium 156, Node 24.22) statt 44.10.1. Die Bildschirmaufnahme behält ihre Regel: Nur ein Hauptfenster darf sie nutzen, Plugin-Ansichten lehnen sie weiterhin ab.',
        'pt-BR': 'Electron 45: o app agora roda no Electron 45.4.1 (Chromium 156, Node 24.22) em vez do 44.10.1. A captura de tela mantém a regra: só uma janela principal pode usá-la, e as visualizações de plugins continuam recusando.',
        'ru-RU': 'Electron 45: приложение теперь работает на Electron 45.4.1 (Chromium 156, Node 24.22) вместо 44.10.1. Для захвата экрана правило прежнее: им может пользоваться только главное окно, а окна плагинов по-прежнему получают отказ.',
        'vi-VN': 'Electron 45: ứng dụng giờ chạy trên Electron 45.4.1 (Chromium 156, Node 24.22) thay cho 44.10.1. Quy tắc chụp màn hình giữ nguyên: chỉ cửa sổ chính được dùng, các khung nhìn plugin vẫn bị từ chối.',
      },
      {
        'zh-TW': '登入資料加密：Git 帳號、外掛密鑰、Navide Marketplace 開發者登入與開發者模式簽章金鑰，改用 Electron 的非同步加密。存什麼、存在哪裡都不變：舊版存的資料照常可用，升級時不會改寫。',
        'en-US': 'Secure storage: Git accounts, plugin secrets, the Navide Marketplace developer sign-in and the Developer Mode signature key now use Electron’s asynchronous encryption. What is stored and where is unchanged: data saved by earlier versions works as before, and nothing is rewritten on upgrade.',
        'ja-JP': '保存データの暗号化：Git アカウント、プラグインのシークレット、Navide Marketplace の開発者サインイン、開発者モードの署名鍵は、Electron の非同期の暗号化を使うようになりました。何をどこに保存するかは変わりません。以前のバージョンで保存したデータはそのまま使え、アップグレード時に書き換えることもありません。',
        'zh-CN': '登录数据加密：Git 账号、插件密钥、Navide Marketplace 开发者登录与开发者模式签名密钥，改用 Electron 的异步加密。存什么、存在哪里都不变：旧版存的数据照常可用，升级时不会改写。',
        'ko-KR': '저장 데이터 암호화: Git 계정, 플러그인 비밀 값, Navide Marketplace 개발자 로그인, 개발자 모드 서명 키가 이제 Electron의 비동기 암호화를 사용합니다. 무엇을 어디에 저장하는지는 그대로이며, 이전 버전에서 저장한 데이터는 그대로 쓸 수 있고 업그레이드할 때 다시 쓰지 않습니다.',
        'es-ES': 'Almacenamiento seguro: las cuentas de Git, los secretos de los plugins, el inicio de sesión de desarrollador de Navide Marketplace y la clave de firma del Modo desarrollador usan ahora el cifrado asíncrono de Electron. Qué se guarda y dónde no cambia: los datos guardados por versiones anteriores funcionan como antes y nada se reescribe al actualizar.',
        'fr-FR': 'Stockage sécurisé : les comptes Git, les secrets des plugins, la connexion développeur de Navide Marketplace et la clé de signature du Mode développeur utilisent désormais le chiffrement asynchrone d’Electron. Ce qui est stocké et où ne change pas : les données enregistrées par les versions précédentes fonctionnent comme avant, et rien n’est réécrit lors de la mise à jour.',
        'de-DE': 'Sichere Speicherung: Git-Konten, Plugin-Geheimnisse, die Entwickleranmeldung für den Navide Marketplace und der Signaturschlüssel des Entwicklermodus nutzen jetzt die asynchrone Verschlüsselung von Electron. Was wo gespeichert wird, bleibt gleich: Von früheren Versionen gespeicherte Daten funktionieren wie bisher, und beim Update wird nichts neu geschrieben.',
        'pt-BR': 'Armazenamento seguro: contas do Git, segredos de plugins, o login de desenvolvedor do Navide Marketplace e a chave de assinatura do Modo desenvolvedor agora usam a criptografia assíncrona do Electron. O que é guardado e onde não muda: os dados salvos por versões anteriores funcionam como antes, e nada é regravado na atualização.',
        'ru-RU': 'Защищённое хранение: аккаунты Git, секреты плагинов, вход разработчика в Navide Marketplace и ключ подписи режима разработчика теперь используют асинхронное шифрование Electron. Что и где хранится, не меняется: данные, сохранённые прежними версиями, работают как раньше, и при обновлении ничего не перезаписывается.',
        'vi-VN': 'Lưu trữ bảo mật: tài khoản Git, bí mật của plugin, đăng nhập nhà phát triển Navide Marketplace và khóa ký của Chế độ nhà phát triển giờ dùng mã hóa bất đồng bộ của Electron. Lưu gì và lưu ở đâu không đổi: dữ liệu do các phiên bản trước lưu vẫn dùng được như cũ, và không có gì bị ghi lại khi nâng cấp.',
      },
      {
        'zh-TW': '官方外掛跟著 Marketplace 更新：Git、Browser、Mini-IDE、Plans 不再停在安裝檔帶的版本。啟動後與每 15 分鐘在背景檢查一次：官方新版驗證通過、要的權限跟內建版完全一樣，就下載並在下次啟動換上；要更多權限的，會變成一般的更新等你核准。離線、連不到或驗證不過時什麼都不改，安裝檔內建的版本也一直留著當備份。你停用或移除的內建外掛不會被動到。',
        'en-US': 'Official plugins follow the Marketplace: Git, Browser, Mini-IDE and Plans no longer stay at the version the installer carries. In the background after launch and every 15 minutes, a newer official version that verifies and asks for exactly what the bundled copy does is downloaded and used from the next launch; one that asks for more shows up as an ordinary update for you to approve. Offline, unreachable or unverifiable, nothing changes, and the installer’s bundled copy stays as the fallback. A bundled plugin you disabled or removed is left alone.',
        'ja-JP': '公式プラグインが Marketplace に合わせて更新：Git、Browser、Mini-IDE、Plans はインストーラーに入っているバージョンのままではなくなりました。起動後と 15 分ごとにバックグラウンドで確認し、検証に通り、内蔵版とまったく同じ権限しか求めない公式の新しいバージョンがあればダウンロードして次回の起動から使います。それ以上の権限を求めるものは、承認を待つ通常の更新として表示されます。オフライン、接続できない、検証に通らない場合は何も変えず、インストーラーの内蔵版も予備として残ります。無効にしたり削除したりした内蔵プラグインには手を付けません。',
        'zh-CN': '官方插件跟随 Marketplace 更新：Git、Browser、Mini-IDE、Plans 不再停在安装包自带的版本。启动后与每 15 分钟在后台检查一次：官方新版验证通过、要的权限跟内置版完全一样，就下载并在下次启动换上；要更多权限的，会变成普通的更新等你批准。离线、连不上或验证不通过时什么都不改，安装包内置的版本也一直保留作备份。你停用或移除的内置插件不会被动到。',
        'ko-KR': '공식 플러그인이 Marketplace를 따라 업데이트: Git, Browser, Mini-IDE, Plans가 더 이상 설치 파일에 들어 있는 버전에 머물지 않습니다. 실행 후와 15분마다 백그라운드에서 확인하여, 검증을 통과하고 기본 제공 버전과 정확히 같은 권한만 요구하는 공식 새 버전이 있으면 내려받아 다음 실행부터 사용합니다. 더 많은 권한을 요구하는 버전은 승인을 기다리는 일반 업데이트로 표시됩니다. 오프라인이거나 연결할 수 없거나 검증에 실패하면 아무것도 바꾸지 않으며, 설치 파일의 기본 제공 버전도 예비로 남습니다. 사용자가 끄거나 제거한 기본 제공 플러그인은 건드리지 않습니다.',
        'es-ES': 'Los plugins oficiales siguen al Marketplace: Git, Browser, Mini-IDE y Plans ya no se quedan en la versión que trae el instalador. En segundo plano, tras el inicio y cada 15 minutos, una versión oficial más nueva que se verifica y pide exactamente lo mismo que la copia integrada se descarga y se usa desde el siguiente inicio; una que pide más aparece como una actualización normal para que la apruebes. Sin conexión, sin acceso o sin verificar, nada cambia, y la copia integrada del instalador se queda como respaldo. Un plugin integrado que desactivaste o quitaste no se toca.',
        'fr-FR': 'Les plugins officiels suivent le Marketplace : Git, Browser, Mini-IDE et Plans ne restent plus à la version fournie par l’installateur. En arrière-plan, après le lancement puis toutes les 15 minutes, une version officielle plus récente qui se vérifie et demande exactement la même chose que la copie intégrée est téléchargée et utilisée dès le lancement suivant ; une version qui demande davantage apparaît comme une mise à jour ordinaire à approuver. Hors ligne, injoignable ou invérifiable, rien ne change, et la copie intégrée de l’installateur reste en secours. Un plugin intégré que vous avez désactivé ou supprimé n’est pas touché.',
        'de-DE': 'Offizielle Plugins folgen dem Marketplace: Git, Browser, Mini-IDE und Plans bleiben nicht mehr auf der Version, die der Installer mitbringt. Im Hintergrund nach dem Start und alle 15 Minuten wird eine neuere offizielle Version, die sich verifizieren lässt und genau dasselbe verlangt wie die mitgelieferte Kopie, heruntergeladen und ab dem nächsten Start verwendet; eine, die mehr verlangt, erscheint als gewöhnliches Update zur Freigabe. Offline, nicht erreichbar oder nicht verifizierbar ändert sich nichts, und die mitgelieferte Kopie des Installers bleibt als Rückfall erhalten. Ein mitgeliefertes Plugin, das Sie deaktiviert oder entfernt haben, bleibt unberührt.',
        'pt-BR': 'Plugins oficiais seguem o Marketplace: Git, Browser, Mini-IDE e Plans não ficam mais presos à versão que vem no instalador. Em segundo plano, após a abertura e a cada 15 minutos, uma versão oficial mais nova que passa na verificação e pede exatamente o mesmo que a cópia embutida é baixada e usada a partir da próxima abertura; uma que pede mais aparece como uma atualização comum para você aprovar. Offline, inacessível ou sem verificação, nada muda, e a cópia embutida do instalador continua como reserva. Um plugin embutido que você desativou ou removeu não é tocado.',
        'ru-RU': 'Официальные плагины обновляются вслед за Marketplace: Git, Browser, Mini-IDE и Plans больше не остаются на версии из установщика. В фоне после запуска и каждые 15 минут более новая официальная версия, которая проходит проверку и запрашивает ровно то же, что и встроенная копия, скачивается и используется со следующего запуска; версия, которой нужно больше, показывается как обычное обновление, ожидающее вашего одобрения. Без сети, без доступа или без успешной проверки ничего не меняется, а встроенная копия из установщика остаётся запасной. Встроенный плагин, который вы отключили или удалили, не трогается.',
        'vi-VN': 'Plugin chính thức cập nhật theo Marketplace: Git, Browser, Mini-IDE và Plans không còn đứng yên ở phiên bản đi kèm bộ cài. Chạy nền sau khi khởi động và mỗi 15 phút, phiên bản chính thức mới hơn nếu xác minh được và chỉ yêu cầu đúng những gì bản tích hợp yêu cầu sẽ được tải về và dùng từ lần khởi động sau; bản yêu cầu nhiều hơn sẽ hiện như một bản cập nhật thông thường chờ bạn phê duyệt. Khi ngoại tuyến, không kết nối được hoặc không xác minh được thì không có gì thay đổi, và bản tích hợp trong bộ cài vẫn được giữ làm dự phòng. Plugin tích hợp mà bạn đã tắt hoặc gỡ bỏ sẽ không bị đụng tới.',
      },
      {
        'zh-TW': '外掛開發套件（已備好、尚未發佈）：npm 的 @navide/plugin-contracts、@navide/plugin-sdk、@navide/plugin-ui 1.0.0，以及 PyPI 的 navide-plugin-sdk 1.0.0 已準備好發佈，但還沒上架。官方外掛現在可以在 Navide repo 之外建置，為之後搬到各自的 repo 做準備；外掛功能不變。',
        'en-US': 'Plugin development packages (ready, not yet published): @navide/plugin-contracts, @navide/plugin-sdk and @navide/plugin-ui 1.0.0 for npm and navide-plugin-sdk 1.0.0 for PyPI are prepared for publishing but not on those registries yet. The official plugins now build outside the Navide repository, ahead of moving to repositories of their own; what they do is unchanged.',
        'ja-JP': 'プラグイン開発パッケージ（準備済み、未公開）：npm 向けの @navide/plugin-contracts、@navide/plugin-sdk、@navide/plugin-ui 1.0.0 と、PyPI 向けの navide-plugin-sdk 1.0.0 は公開の準備ができていますが、まだ公開していません。公式プラグインは Navide のリポジトリの外でビルドできるようになり、それぞれのリポジトリへ移る準備が進みました。プラグインの機能は変わりません。',
        'zh-CN': '插件开发套件（已备好、尚未发布）：npm 的 @navide/plugin-contracts、@navide/plugin-sdk、@navide/plugin-ui 1.0.0，以及 PyPI 的 navide-plugin-sdk 1.0.0 已准备好发布，但还没上架。官方插件现在可以在 Navide 仓库之外构建，为之后搬到各自的仓库做准备；插件功能不变。',
        'ko-KR': '플러그인 개발 패키지(준비 완료, 아직 미게시): npm용 @navide/plugin-contracts, @navide/plugin-sdk, @navide/plugin-ui 1.0.0과 PyPI용 navide-plugin-sdk 1.0.0은 게시 준비가 끝났지만 아직 게시되지 않았습니다. 공식 플러그인은 이제 Navide 저장소 밖에서 빌드할 수 있어 각자의 저장소로 옮길 준비가 되었으며, 플러그인 기능은 그대로입니다.',
        'es-ES': 'Paquetes para desarrollar plugins (listos, aún sin publicar): @navide/plugin-contracts, @navide/plugin-sdk y @navide/plugin-ui 1.0.0 para npm, y navide-plugin-sdk 1.0.0 para PyPI, están preparados para publicarse pero todavía no están en esos registros. Los plugins oficiales ya se compilan fuera del repositorio de Navide, como paso previo a tener repositorios propios; lo que hacen no cambia.',
        'fr-FR': 'Paquets de développement de plugins (prêts, pas encore publiés) : @navide/plugin-contracts, @navide/plugin-sdk et @navide/plugin-ui 1.0.0 pour npm, et navide-plugin-sdk 1.0.0 pour PyPI, sont prêts à être publiés mais ne sont pas encore sur ces registres. Les plugins officiels se compilent désormais hors du dépôt Navide, en vue de leur passage dans des dépôts à eux ; ce qu’ils font ne change pas.',
        'de-DE': 'Pakete für die Plugin-Entwicklung (bereit, noch nicht veröffentlicht): @navide/plugin-contracts, @navide/plugin-sdk und @navide/plugin-ui 1.0.0 für npm sowie navide-plugin-sdk 1.0.0 für PyPI sind für die Veröffentlichung vorbereitet, aber noch nicht in diesen Registries. Die offiziellen Plugins lassen sich jetzt außerhalb des Navide-Repositorys bauen, als Vorbereitung auf eigene Repositorys; was sie tun, bleibt gleich.',
        'pt-BR': 'Pacotes para desenvolver plugins (prontos, ainda não publicados): @navide/plugin-contracts, @navide/plugin-sdk e @navide/plugin-ui 1.0.0 para o npm, e navide-plugin-sdk 1.0.0 para o PyPI, estão preparados para publicação, mas ainda não estão nesses registros. Os plugins oficiais agora são compilados fora do repositório do Navide, preparando a mudança para repositórios próprios; o que eles fazem não muda.',
        'ru-RU': 'Пакеты для разработки плагинов (готовы, ещё не опубликованы): @navide/plugin-contracts, @navide/plugin-sdk и @navide/plugin-ui 1.0.0 для npm, а также navide-plugin-sdk 1.0.0 для PyPI подготовлены к публикации, но в этих реестрах их пока нет. Официальные плагины теперь собираются вне репозитория Navide — это подготовка к переезду в собственные репозитории; что они делают, не меняется.',
        'vi-VN': 'Gói phát triển plugin (đã sẵn sàng, chưa phát hành): @navide/plugin-contracts, @navide/plugin-sdk và @navide/plugin-ui 1.0.0 cho npm cùng navide-plugin-sdk 1.0.0 cho PyPI đã được chuẩn bị để phát hành nhưng chưa có trên các kho đó. Các plugin chính thức giờ được dựng bên ngoài kho mã Navide, chuẩn bị chuyển sang kho riêng; chức năng của chúng không đổi.',
      },
      {
        'zh-TW': 'Antigravity 登入：在 Antigravity CLI 自己的分格登入後，設定的 CLI Agents 卡片與帳號頁不會再一直顯示未登入、要重開 Navide 才更新。打開這兩頁就會重新讀取；macOS 上開著的設定頁也會自己更新。',
        'en-US': 'Antigravity sign-in: after you sign in to the Antigravity CLI from its own pane, the CLI Agents card and the Accounts page in Settings no longer show it signed out until Navide restarts. Opening either page reads the state again, and on macOS an open Settings page updates by itself.',
        'ja-JP': 'Antigravity のサインイン：Antigravity CLI に専用のペインからサインインしたあと、設定の CLI Agents カードとアカウントページが、Navide を再起動するまで未サインインのままになることはなくなりました。どちらのページも開くたびに状態を読み直し、macOS では開いたままの設定ページも自動で更新されます。',
        'zh-CN': 'Antigravity 登录：在 Antigravity CLI 自己的分格登录后，设置的 CLI Agents 卡片与账号页不会再一直显示未登录、要重开 Navide 才更新。打开这两页就会重新读取；macOS 上开着的设置页也会自己更新。',
        'ko-KR': 'Antigravity 로그인: Antigravity CLI 전용 패널에서 로그인한 뒤, 설정의 CLI Agents 카드와 계정 페이지가 Navide를 다시 시작할 때까지 로그아웃 상태로 보이던 문제가 해결되었습니다. 두 페이지 중 하나를 열면 상태를 다시 읽고, macOS에서는 열려 있는 설정 페이지도 저절로 업데이트됩니다.',
        'es-ES': 'Inicio de sesión de Antigravity: después de iniciar sesión en el CLI de Antigravity desde su propio panel, la tarjeta CLI Agents y la página Cuentas de Ajustes ya no lo muestran sin sesión hasta reiniciar Navide. Abrir cualquiera de las dos vuelve a leer el estado, y en macOS una página de Ajustes abierta se actualiza sola.',
        'fr-FR': 'Connexion Antigravity : après une connexion au CLI Antigravity depuis son propre panneau, la carte CLI Agents et la page Comptes des Paramètres ne l’affichent plus comme déconnecté jusqu’au redémarrage de Navide. Ouvrir l’une ou l’autre relit l’état, et sous macOS une page de Paramètres ouverte se met à jour toute seule.',
        'de-DE': 'Antigravity-Anmeldung: Nach der Anmeldung beim Antigravity-CLI in seinem eigenen Bereich zeigen die Karte CLI Agents und die Seite Konten in den Einstellungen es nicht mehr bis zum Neustart von Navide als abgemeldet an. Das Öffnen einer der beiden Seiten liest den Status neu, und unter macOS aktualisiert sich eine offene Einstellungsseite von selbst.',
        'pt-BR': 'Login do Antigravity: depois de entrar no CLI do Antigravity pelo próprio painel, o cartão CLI Agents e a página Contas das Configurações não o mostram mais como desconectado até reiniciar o Navide. Abrir qualquer uma das duas lê o estado de novo, e no macOS uma página de Configurações aberta se atualiza sozinha.',
        'ru-RU': 'Вход в Antigravity: после входа в Antigravity CLI из его собственной панели карточка CLI Agents и страница «Аккаунты» в настройках больше не показывают его как невошедший до перезапуска Navide. Открытие любой из этих страниц заново считывает состояние, а в macOS открытая страница настроек обновляется сама.',
        'vi-VN': 'Đăng nhập Antigravity: sau khi đăng nhập Antigravity CLI từ khung riêng của nó, thẻ CLI Agents và trang Tài khoản trong Cài đặt không còn hiện là chưa đăng nhập cho tới khi khởi động lại Navide. Mở một trong hai trang sẽ đọc lại trạng thái, và trên macOS trang Cài đặt đang mở cũng tự cập nhật.',
      },
      {
        'zh-TW': 'Telegram 快速新增：第一次連 Telegram 很慢時，用正確的 Token 新增 Bot 不會再在 10 秒後逾時。Token 檢查遇到網路失敗會重試，快速新增最多等 25 秒；失敗時會說清楚是 Token 被拒、連不到 Telegram（網路、防火牆或系統代理），還是這個 Bot 已經被別的程式使用（409）。',
        'en-US': 'Telegram Quick Add: adding a bot with a valid token no longer times out after 10 seconds when the first connection to Telegram is slow. The token check is retried after a network failure and Quick Add waits up to 25 seconds; a failure now says whether Telegram refused the token, could not be reached (network, firewall or system proxy), or the bot is already used by another program (409).',
        'ja-JP': 'Telegram のクイック追加：Telegram への最初の接続が遅くても、正しいトークンでの bot の追加が 10 秒でタイムアウトすることはなくなりました。トークンの確認はネットワークエラーのあと再試行され、クイック追加は最大 25 秒待ちます。失敗したときは、Telegram がトークンを拒否したのか、Telegram に接続できなかったのか（ネットワーク、ファイアウォール、システムのプロキシ）、その bot がすでに別のプログラムで使われているのか（409）を示します。',
        'zh-CN': 'Telegram 快速添加：第一次连 Telegram 很慢时，用正确的 Token 添加 Bot 不会再在 10 秒后超时。Token 检查遇到网络失败会重试，快速添加最多等 25 秒；失败时会说清楚是 Token 被拒、连不上 Telegram（网络、防火墙或系统代理），还是这个 Bot 已经被别的程序使用（409）。',
        'ko-KR': 'Telegram 빠른 추가: Telegram 첫 연결이 느려도 올바른 토큰으로 bot을 추가할 때 10초 만에 시간 초과되지 않습니다. 토큰 확인은 네트워크 오류 후 다시 시도되고 빠른 추가는 최대 25초를 기다립니다. 실패하면 Telegram이 토큰을 거부했는지, Telegram에 연결할 수 없었는지(네트워크, 방화벽, 시스템 프록시), bot을 이미 다른 프로그램이 쓰고 있는지(409)를 알려 줍니다.',
        'es-ES': 'Añadido rápido de Telegram: añadir un bot con un token válido ya no agota el tiempo a los 10 segundos cuando la primera conexión con Telegram es lenta. La comprobación del token se reintenta tras un fallo de red y el añadido rápido espera hasta 25 segundos; si falla, ahora dice si Telegram rechazó el token, si no se pudo llegar a Telegram (red, cortafuegos o proxy del sistema) o si otro programa ya usa el bot (409).',
        'fr-FR': 'Ajout rapide Telegram : ajouter un bot avec un jeton valide n’expire plus au bout de 10 secondes quand la première connexion à Telegram est lente. La vérification du jeton est retentée après une erreur réseau et l’ajout rapide attend jusqu’à 25 secondes ; en cas d’échec, il indique désormais si Telegram a refusé le jeton, s’il était injoignable (réseau, pare-feu ou proxy système) ou si le bot est déjà utilisé par un autre programme (409).',
        'de-DE': 'Telegram-Schnellhinzufügen: Einen Bot mit gültigem Token hinzuzufügen läuft nicht mehr nach 10 Sekunden ab, wenn die erste Verbindung zu Telegram langsam ist. Die Token-Prüfung wird nach einem Netzwerkfehler wiederholt, und das Schnellhinzufügen wartet bis zu 25 Sekunden; ein Fehler sagt jetzt, ob Telegram das Token abgelehnt hat, nicht erreichbar war (Netzwerk, Firewall oder System-Proxy) oder der Bot bereits von einem anderen Programm verwendet wird (409).',
        'pt-BR': 'Adição rápida do Telegram: adicionar um bot com um token válido não expira mais após 10 segundos quando a primeira conexão com o Telegram é lenta. A verificação do token é repetida após uma falha de rede e a adição rápida espera até 25 segundos; uma falha agora diz se o Telegram recusou o token, se não foi possível alcançá-lo (rede, firewall ou proxy do sistema) ou se o bot já é usado por outro programa (409).',
        'ru-RU': 'Быстрое добавление Telegram: добавление бота с правильным токеном больше не обрывается через 10 секунд, если первое подключение к Telegram медленное. Проверка токена повторяется после сетевой ошибки, а быстрое добавление ждёт до 25 секунд; при неудаче теперь сказано, отклонил ли Telegram токен, был ли Telegram недоступен (сеть, брандмауэр или системный прокси) или бот уже используется другой программой (409).',
        'vi-VN': 'Thêm nhanh Telegram: thêm bot bằng token hợp lệ không còn hết thời gian chờ sau 10 giây khi kết nối đầu tiên tới Telegram chậm. Việc kiểm tra token được thử lại sau lỗi mạng và thêm nhanh chờ tối đa 25 giây; khi thất bại, thông báo nói rõ Telegram từ chối token, không kết nối được Telegram (mạng, tường lửa hoặc proxy hệ thống), hay bot đã được chương trình khác sử dụng (409).',
      },
      {
        'zh-TW': '中斷後放回輸入框的 prompt：中斷讓 Claude Code 把 prompt 放回輸入框時，下一則訊息原本會接在後面、兩段被當成一個 prompt 送出。現在 Navide 打字進 Claude Code 分格前會先清掉中斷留下的內容，不再併送；如果清掉的是你自己的 prompt，會跳出不會自動消失的通知，可以按「還原」放回輸入框（不按 Enter）或「複製」。你正在打的字不會被清，訊息會等你。其他 CLI 不受影響。',
        'en-US': 'Interrupted prompts: when an interrupt made Claude Code put a prompt back in its input box, the next message was typed after it and both were sent as one prompt. Navide now clears what the interrupt left before typing into a Claude Code pane, so they are no longer sent together. If it was your own prompt, a notice stays until dismissed, with Restore (puts the text back without pressing Enter) and Copy. A line you are typing is never cleared; delivery waits. Other CLIs are unchanged.',
        'ja-JP': '中断後に入力欄へ戻されたプロンプト：中断によって Claude Code がプロンプトを入力欄に戻したとき、次のメッセージがその後ろに入力され、両方が 1 つのプロンプトとして送られていました。Navide は Claude Code のペインに入力する前に中断で残った内容を消すようになり、まとめて送られることはなくなりました。消したのが自分のプロンプトだった場合は、閉じるまで消えない通知が出て、「元に戻す」（Enter は押さずに入力欄へ戻す）と「コピー」を選べます。入力中の行は消さず、配信は待ちます。ほかの CLI は変わりません。',
        'zh-CN': '中断后放回输入框的 prompt：中断让 Claude Code 把 prompt 放回输入框时，下一条消息原本会接在后面、两段被当成一个 prompt 发出。现在 Navide 往 Claude Code 分格输入前会先清掉中断留下的内容，不再合并发送；如果清掉的是你自己的 prompt，会弹出不会自动消失的通知，可以点“还原”放回输入框（不按 Enter）或“复制”。你正在输入的内容不会被清，消息会等你。其他 CLI 不受影响。',
        'ko-KR': '중단 후 입력창으로 돌아간 프롬프트: 중단으로 Claude Code가 프롬프트를 입력창에 되돌려 놓으면 다음 메시지가 그 뒤에 입력되어 둘이 하나의 프롬프트로 전송되었습니다. 이제 Navide는 Claude Code 패널에 입력하기 전에 중단으로 남은 내용을 지우므로 함께 전송되지 않습니다. 지운 것이 사용자 자신의 프롬프트였다면 닫을 때까지 남는 알림이 뜨고, "복원"(Enter를 누르지 않고 입력창에 되돌림)과 "복사"를 쓸 수 있습니다. 입력 중인 줄은 지우지 않으며 전달은 기다립니다. 다른 CLI는 바뀌지 않습니다.',
        'es-ES': 'Prompts interrumpidos: cuando una interrupción hacía que Claude Code devolviera un prompt a su cuadro de entrada, el siguiente mensaje se escribía detrás y ambos se enviaban como un solo prompt. Ahora Navide borra lo que dejó la interrupción antes de escribir en un panel de Claude Code, así que ya no se envían juntos. Si era tu propio prompt, un aviso permanece hasta que lo cierres, con Restaurar (devuelve el texto sin pulsar Intro) y Copiar. Una línea que estás escribiendo nunca se borra: la entrega espera. Los demás CLI no cambian.',
        'fr-FR': 'Prompts interrompus : quand une interruption faisait remettre un prompt dans la zone de saisie de Claude Code, le message suivant était tapé à la suite et les deux partaient comme un seul prompt. Navide efface désormais ce que l’interruption a laissé avant de taper dans un panneau Claude Code, si bien qu’ils ne partent plus ensemble. Si c’était votre propre prompt, un avis reste affiché jusqu’à sa fermeture, avec Restaurer (remet le texte sans appuyer sur Entrée) et Copier. Une ligne que vous êtes en train de taper n’est jamais effacée : la remise attend. Les autres CLI ne changent pas.',
        'de-DE': 'Unterbrochene Prompts: Wenn eine Unterbrechung Claude Code einen Prompt zurück ins Eingabefeld legen ließ, wurde die nächste Nachricht dahinter getippt und beide gingen als ein Prompt hinaus. Navide leert jetzt, was die Unterbrechung hinterlassen hat, bevor es in einen Claude-Code-Bereich tippt, sodass sie nicht mehr zusammen gesendet werden. War es Ihr eigener Prompt, bleibt ein Hinweis stehen, bis Sie ihn schließen, mit Wiederherstellen (setzt den Text zurück, ohne Enter zu drücken) und Kopieren. Eine Zeile, die Sie gerade tippen, wird nie geleert; die Zustellung wartet. Andere CLIs sind unverändert.',
        'pt-BR': 'Prompts interrompidos: quando uma interrupção fazia o Claude Code devolver um prompt à caixa de entrada, a mensagem seguinte era digitada depois dele e os dois eram enviados como um só prompt. Agora o Navide limpa o que a interrupção deixou antes de digitar em um painel do Claude Code, então eles não são mais enviados juntos. Se era o seu próprio prompt, um aviso fica até você fechá-lo, com Restaurar (devolve o texto sem pressionar Enter) e Copiar. Uma linha que você está digitando nunca é apagada; a entrega espera. Os outros CLIs não mudam.',
        'ru-RU': 'Прерванные запросы: когда после прерывания Claude Code возвращал запрос в поле ввода, следующее сообщение вводилось следом, и оба уходили как один запрос. Теперь Navide перед вводом в панель Claude Code очищает то, что осталось после прерывания, поэтому они больше не отправляются вместе. Если это был ваш собственный запрос, уведомление остаётся, пока вы его не закроете, с кнопками «Восстановить» (возвращает текст без нажатия Enter) и «Копировать». Строка, которую вы набираете, никогда не очищается — доставка ждёт. Другие CLI не изменились.',
        'vi-VN': 'Prompt bị ngắt: khi một lần ngắt khiến Claude Code đặt prompt trở lại ô nhập, tin nhắn tiếp theo bị gõ nối phía sau và cả hai bị gửi thành một prompt. Giờ Navide xóa phần do lần ngắt để lại trước khi gõ vào khung Claude Code, nên chúng không còn bị gửi chung. Nếu đó là prompt của chính bạn, một thông báo sẽ ở lại cho tới khi bạn đóng, với nút Khôi phục (đặt lại văn bản mà không nhấn Enter) và Sao chép. Dòng bạn đang gõ không bao giờ bị xóa; việc gửi sẽ chờ. Các CLI khác không đổi.',
      },
      {
        'zh-TW': '遠端容器分格（實驗功能）：用 Docker bridge 網路的容器，如果主機的 sshd 把工具通道綁在 127.0.0.1，連線測試現在會直接說明，並寫出修法：在主機的 /etc/ssh/sshd_config 加上 GatewayPorts clientspecified 並重啟 sshd，或改用 host 網路（附複製按鈕）。Navide 不會自己改主機的 sshd 設定。',
        'en-US': 'Remote container panes (experimental): for a container on Docker’s bridge network, the connection test now says when the host’s sshd bound the tools tunnel to 127.0.0.1, and names the fix: add GatewayPorts clientspecified to the host’s /etc/ssh/sshd_config and restart sshd, or use host networking (with a Copy button). Navide never changes the host’s sshd configuration.',
        'ja-JP': 'リモートコンテナのペイン（試験的）：Docker の bridge ネットワーク上のコンテナで、ホストの sshd がツール用トンネルを 127.0.0.1 にバインドしていると、接続テストがそのことを伝え、直し方を示すようになりました。ホストの /etc/ssh/sshd_config に GatewayPorts clientspecified を追加して sshd を再起動するか、host ネットワークを使います（コピーボタン付き）。Navide がホストの sshd の設定を変えることはありません。',
        'zh-CN': '远程容器分格（实验功能）：使用 Docker bridge 网络的容器，如果主机的 sshd 把工具通道绑在 127.0.0.1，连接测试现在会直接说明，并写出修法：在主机的 /etc/ssh/sshd_config 加上 GatewayPorts clientspecified 并重启 sshd，或改用 host 网络（附复制按钮）。Navide 不会自己改主机的 sshd 配置。',
        'ko-KR': '원격 컨테이너 패널(실험 기능): Docker bridge 네트워크의 컨테이너에서 호스트의 sshd가 도구 터널을 127.0.0.1에 바인딩했다면, 이제 연결 테스트가 그 사실과 해결 방법을 알려 줍니다. 호스트의 /etc/ssh/sshd_config에 GatewayPorts clientspecified를 추가하고 sshd를 다시 시작하거나, host 네트워크를 사용하세요(복사 버튼 제공). Navide는 호스트의 sshd 설정을 직접 바꾸지 않습니다.',
        'es-ES': 'Paneles de contenedor remoto (experimental): para un contenedor en la red bridge de Docker, la prueba de conexión indica ahora cuándo el sshd del host ató el túnel de herramientas a 127.0.0.1 y dice cómo arreglarlo: añade GatewayPorts clientspecified al /etc/ssh/sshd_config del host y reinicia sshd, o usa la red host (con un botón Copiar). Navide nunca cambia la configuración de sshd del host.',
        'fr-FR': 'Panneaux de conteneur distant (expérimental) : pour un conteneur sur le réseau bridge de Docker, le test de connexion signale désormais que le sshd de l’hôte a lié le tunnel des outils à 127.0.0.1, et indique la correction : ajoutez GatewayPorts clientspecified au /etc/ssh/sshd_config de l’hôte et redémarrez sshd, ou utilisez le réseau host (avec un bouton Copier). Navide ne modifie jamais la configuration sshd de l’hôte.',
        'de-DE': 'Remote-Container-Bereiche (experimentell): Bei einem Container im Bridge-Netzwerk von Docker sagt der Verbindungstest jetzt, wenn der sshd des Hosts den Tool-Tunnel an 127.0.0.1 gebunden hat, und nennt die Abhilfe: GatewayPorts clientspecified in /etc/ssh/sshd_config des Hosts eintragen und sshd neu starten oder Host-Networking verwenden (mit Kopieren-Schaltfläche). Navide ändert die sshd-Konfiguration des Hosts nie.',
        'pt-BR': 'Painéis de contêiner remoto (experimental): para um contêiner na rede bridge do Docker, o teste de conexão agora avisa quando o sshd do host vinculou o túnel das ferramentas a 127.0.0.1 e diz como corrigir: adicione GatewayPorts clientspecified ao /etc/ssh/sshd_config do host e reinicie o sshd, ou use a rede host (com um botão Copiar). O Navide nunca altera a configuração do sshd do host.',
        'ru-RU': 'Панели удалённого контейнера (экспериментально): для контейнера в сети bridge Docker проверка подключения теперь сообщает, что sshd хоста привязал туннель инструментов к 127.0.0.1, и называет решение: добавьте GatewayPorts clientspecified в /etc/ssh/sshd_config хоста и перезапустите sshd или используйте сеть host (есть кнопка копирования). Navide никогда не меняет настройки sshd хоста.',
        'vi-VN': 'Khung container từ xa (thử nghiệm): với container dùng mạng bridge của Docker, bài kiểm tra kết nối giờ cho biết khi sshd của máy chủ đã gắn đường hầm công cụ vào 127.0.0.1, và nêu cách sửa: thêm GatewayPorts clientspecified vào /etc/ssh/sshd_config của máy chủ rồi khởi động lại sshd, hoặc dùng mạng host (có nút Sao chép). Navide không bao giờ tự sửa cấu hình sshd của máy chủ.',
      },
      {
        'zh-TW': '廣播與訊息：視窗沒收到頻道 push 的回覆時（連線斷掉或太慢），不會再把同一則訊息打進分格第二次，而是用同一個 push id 回頭確認結果；100 秒後仍沒有答案，訊息面板會顯示「已送達、未確認」，不重送也不丟掉。改完設定、角色、pipeline 等馬上關掉視窗，變更也不會只做一半，其他視窗照樣收到更新。',
        'en-US': 'Broadcasts and messages: when a window loses the answer to a channel push (a dropped connection or a slow push), it no longer types the same message into the pane a second time; it asks again under the same push id. A message still unanswered after 100 seconds shows in the Messages panel as delivered but unconfirmed, neither resent nor dropped. Closing a window right after changing settings, roles, pipelines and the like no longer leaves the change half done, and the other windows still hear about it.',
        'ja-JP': 'ブロードキャストとメッセージ：チャンネルへのプッシュの応答をウィンドウが受け取れなかったとき（接続が切れた、または遅すぎた）、同じメッセージをペインにもう一度入力することはなくなり、同じ push id で結果を問い合わせます。100 秒たっても応答がないメッセージは、メッセージパネルに「配信済み・未確認」と表示され、再送も破棄もしません。設定、ロール、パイプラインなどを変更した直後にウィンドウを閉じても、変更が途中で止まることはなく、ほかのウィンドウにも伝わります。',
        'zh-CN': '广播与消息：窗口没收到频道 push 的回复时（连接断开或太慢），不会再把同一条消息输入分格第二次，而是用同一个 push id 回头确认结果；100 秒后仍没有答复，消息面板会显示“已送达、未确认”，不重发也不丢弃。改完设置、角色、pipeline 等马上关掉窗口，变更也不会只做一半，其他窗口照样收到更新。',
        'ko-KR': '브로드캐스트와 메시지: 창이 채널 push의 응답을 받지 못했을 때(연결이 끊기거나 너무 느릴 때) 같은 메시지를 패널에 다시 입력하지 않고, 같은 push id로 결과를 다시 묻습니다. 100초가 지나도 응답이 없는 메시지는 메시지 패널에 "전달됨, 확인 안 됨"으로 표시되며 다시 보내지도 버리지도 않습니다. 설정, 역할, 파이프라인 등을 바꾼 직후 창을 닫아도 변경이 반쯤에서 멈추지 않고, 다른 창에도 그대로 알려집니다.',
        'es-ES': 'Difusiones y mensajes: cuando una ventana pierde la respuesta a un envío a un canal (una conexión caída o un envío lento), ya no escribe el mismo mensaje en el panel por segunda vez; vuelve a preguntar con el mismo id de envío. Un mensaje sin respuesta tras 100 segundos aparece en el panel Mensajes como entregado pero sin confirmar, sin reenviarse ni descartarse. Cerrar una ventana justo después de cambiar ajustes, roles, pipelines y similares ya no deja el cambio a medias, y las demás ventanas se enteran igualmente.',
        'fr-FR': 'Diffusions et messages : quand une fenêtre perd la réponse à un envoi vers un canal (connexion coupée ou envoi trop lent), elle ne tape plus le même message une seconde fois dans le panneau ; elle redemande sous le même identifiant d’envoi. Un message toujours sans réponse au bout de 100 secondes apparaît dans le panneau Messages comme remis mais non confirmé, ni renvoyé ni abandonné. Fermer une fenêtre juste après avoir modifié des paramètres, des rôles, des pipelines et autres ne laisse plus la modification à moitié faite, et les autres fenêtres en sont quand même informées.',
        'de-DE': 'Broadcasts und Nachrichten: Verliert ein Fenster die Antwort auf einen Push an einen Kanal (abgebrochene Verbindung oder zu langsamer Push), tippt es dieselbe Nachricht nicht mehr ein zweites Mal in den Bereich, sondern fragt unter derselben Push-ID erneut nach. Eine Nachricht, die nach 100 Sekunden noch unbeantwortet ist, erscheint im Bereich Nachrichten als zugestellt, aber unbestätigt, weder erneut gesendet noch verworfen. Wird ein Fenster direkt nach einer Änderung an Einstellungen, Rollen, Pipelines und Ähnlichem geschlossen, bleibt die Änderung nicht mehr halb fertig, und die anderen Fenster erfahren trotzdem davon.',
        'pt-BR': 'Transmissões e mensagens: quando uma janela perde a resposta de um envio para um canal (conexão caída ou envio lento), ela não digita mais a mesma mensagem no painel uma segunda vez; pergunta de novo com o mesmo id de envio. Uma mensagem ainda sem resposta após 100 segundos aparece no painel Mensagens como entregue, mas não confirmada, sem ser reenviada nem descartada. Fechar uma janela logo após mudar configurações, papéis, pipelines e afins não deixa mais a mudança pela metade, e as outras janelas ficam sabendo do mesmo jeito.',
        'ru-RU': 'Рассылки и сообщения: если окно не получило ответ на отправку в канал (оборвалось соединение или отправка шла слишком долго), оно больше не вводит то же сообщение в панель второй раз, а переспрашивает по тому же push id. Сообщение без ответа через 100 секунд показывается на панели сообщений как доставленное, но не подтверждённое — его не отправляют повторно и не отбрасывают. Если закрыть окно сразу после изменения настроек, ролей, конвейеров и т. п., изменение больше не остаётся сделанным наполовину, а другие окна всё равно о нём узнают.',
        'vi-VN': 'Phát tin và tin nhắn: khi một cửa sổ mất phản hồi của lần đẩy tới kênh (mất kết nối hoặc đẩy quá chậm), nó không còn gõ cùng một tin nhắn vào khung lần thứ hai mà hỏi lại bằng cùng push id. Tin nhắn vẫn chưa có phản hồi sau 100 giây sẽ hiện trong bảng Tin nhắn là đã gửi nhưng chưa xác nhận, không gửi lại cũng không bỏ đi. Đóng cửa sổ ngay sau khi đổi cài đặt, vai trò, pipeline và những thứ tương tự không còn để thay đổi làm dở dang, và các cửa sổ khác vẫn được báo.',
      },
    ],
  },
  {
    version: '0.2.44',
    title: {
      'zh-TW': '訊息投遞更可靠、Navide 工具斷線可原地重連，以及實驗性的遠端容器分格',
      'en-US': 'More Reliable Message Delivery, In-Place Reconnect for Navide Tools and Experimental Remote Container Panes',
      'ja-JP': 'メッセージ配信がより確実に、Navide ツールの切断をその場で再接続、試験的なリモートコンテナのペイン',
      'zh-CN': '消息投递更可靠、Navide 工具断线可原地重连，以及实验性的远程容器分格',
      'ko-KR': '더 확실한 메시지 전달, Navide 도구 연결이 끊겨도 그 자리에서 다시 연결, 실험적인 원격 컨테이너 패널',
      'es-ES': 'Entrega de mensajes más fiable, reconexión en el sitio de las herramientas de Navide y paneles de contenedor remoto experimentales',
      'fr-FR': 'Remise des messages plus fiable, reconnexion sur place des outils Navide et panneaux de conteneur distant expérimentaux',
      'de-DE': 'Zuverlässigere Nachrichtenzustellung, Neuverbindung der Navide-Tools an Ort und Stelle und experimentelle Remote-Container-Bereiche',
      'pt-BR': 'Entrega de mensagens mais confiável, reconexão no lugar das ferramentas do Navide e painéis de contêiner remoto experimentais',
      'ru-RU': 'Надёжнее доставка сообщений, переподключение инструментов Navide на месте и экспериментальные панели удалённого контейнера',
      'vi-VN': 'Gửi tin nhắn đáng tin cậy hơn, kết nối lại công cụ Navide ngay tại chỗ và khung container từ xa thử nghiệm',
    },
    highlights: [
      {
        'zh-TW': '訊息投遞：送往分格的訊息遇到後端卡頓而逾時時，會自動重送（已輸入的部分不會重打一次），重試幾次仍失敗才回報；聊天裡的投遞失敗通知會寫出是哪個分格，並附重送按鈕。Telegram 傳來的聯絡人、位置、地點與貼圖，現在會轉成一行文字送進分格；分格收不了的類型（投票、骰子、限時動態等）會在聊天裡回覆「不支援，沒有送進分格」，不再無聲消失。',
        'en-US': 'Message delivery: a message to a pane that times out while the backend is stalled is now resent (a part already typed is not typed twice) and fails only after a few more tries; a failed-delivery notice in the chat names the pane and offers a resend button. Contacts, locations, venues and stickers sent from Telegram now reach the pane as a line of text, and kinds no pane can take (polls, dice, stories and so on) are answered in the chat as not supported and not sent to the pane, instead of disappearing without a word.',
        'ja-JP': 'メッセージ配信：バックエンドが詰まってペインへのメッセージがタイムアウトしたときは自動で送り直し（入力済みの部分を二重に打つことはありません）、何度か試しても届かないときだけ失敗を知らせます。チャットに届く配信失敗の通知にはペイン名が入り、再送ボタンが付きます。Telegram から送られた連絡先・位置情報・場所・スタンプは 1 行のテキストとしてペインに届くようになり、ペインが受け取れない種類（投票、サイコロ、ストーリーなど）はチャットで「未対応のためペインに送っていません」と返信し、黙って消えることはなくなりました。',
        'zh-CN': '消息投递：发往分格的消息遇到后端卡顿而超时时，会自动重发（已输入的部分不会重打一次），重试几次仍失败才报告；聊天里的投递失败通知会写出是哪个分格，并附重发按钮。Telegram 发来的联系人、位置、地点与贴纸，现在会转成一行文字送进分格；分格收不了的类型（投票、骰子、快拍等）会在聊天里回复“不支持，没有送进分格”，不再无声消失。',
        'ko-KR': '메시지 전달: 백엔드가 멈춰 패널로 가는 메시지가 시간 초과되면 자동으로 다시 보내고(이미 입력된 부분을 두 번 입력하지 않음), 몇 번 더 시도해도 실패할 때만 알립니다. 채팅의 전달 실패 알림에는 어느 패널인지 적히고 다시 보내기 버튼이 붙습니다. Telegram에서 보낸 연락처, 위치, 장소, 스티커는 이제 한 줄 텍스트로 패널에 전달되며, 패널이 받을 수 없는 종류(투표, 주사위, 스토리 등)는 채팅에 "지원되지 않아 패널로 보내지 않음"이라고 답해 아무 말 없이 사라지지 않습니다.',
        'es-ES': 'Entrega de mensajes: un mensaje a un panel que agota el tiempo mientras el backend está atascado ahora se reenvía (lo que ya se escribió no se escribe dos veces) y solo falla tras unos cuantos intentos más; el aviso de entrega fallida en el chat indica el panel y ofrece un botón para reenviar. Los contactos, ubicaciones, lugares y stickers enviados desde Telegram llegan ahora al panel como una línea de texto, y los tipos que ningún panel admite (encuestas, dados, historias, etc.) se responden en el chat como no compatibles y no enviados al panel, en vez de desaparecer sin aviso.',
        'fr-FR': 'Remise des messages : un message vers un panneau qui expire pendant que le backend est bloqué est désormais renvoyé (ce qui a déjà été saisi ne l’est pas deux fois) et n’échoue qu’après quelques nouvelles tentatives ; l’avis d’échec dans la discussion nomme le panneau et propose un bouton de renvoi. Les contacts, positions, lieux et stickers envoyés depuis Telegram arrivent maintenant dans le panneau sous forme d’une ligne de texte, et les types qu’aucun panneau ne peut recevoir (sondages, dés, stories, etc.) reçoivent dans la discussion une réponse indiquant qu’ils ne sont pas pris en charge ni transmis au panneau, au lieu de disparaître sans un mot.',
        'de-DE': 'Nachrichtenzustellung: Eine Nachricht an einen Bereich, die abläuft, während das Backend hängt, wird jetzt erneut gesendet (bereits Eingegebenes wird nicht doppelt getippt) und schlägt erst nach einigen weiteren Versuchen fehl; der Hinweis auf eine fehlgeschlagene Zustellung im Chat nennt den Bereich und bietet eine Schaltfläche zum erneuten Senden. Kontakte, Standorte, Orte und Sticker aus Telegram kommen jetzt als Textzeile im Bereich an, und Arten, die kein Bereich annehmen kann (Umfragen, Würfel, Storys usw.), werden im Chat als nicht unterstützt und nicht an den Bereich gesendet beantwortet, statt kommentarlos zu verschwinden.',
        'pt-BR': 'Entrega de mensagens: uma mensagem para um painel que expira enquanto o backend está travado agora é reenviada (o que já foi digitado não é digitado de novo) e só falha após mais algumas tentativas; o aviso de falha de entrega no chat diz qual é o painel e oferece um botão para reenviar. Contatos, localizações, locais e figurinhas enviados pelo Telegram agora chegam ao painel como uma linha de texto, e os tipos que nenhum painel aceita (enquetes, dados, stories etc.) são respondidos no chat como não suportados e não enviados ao painel, em vez de sumirem sem aviso.',
        'ru-RU': 'Доставка сообщений: сообщение в панель, у которого истекло время ожидания, пока бэкенд был занят, теперь отправляется повторно (уже набранная часть не вводится дважды) и считается неудачным только после ещё нескольких попыток; уведомление о неудачной доставке в чате называет панель и предлагает кнопку повторной отправки. Контакты, геопозиции, места и стикеры из Telegram теперь приходят в панель строкой текста, а на типы, которые панель принять не может (опросы, кубики, истории и т. п.), в чате приходит ответ, что они не поддерживаются и не отправлены в панель, вместо того чтобы молча пропадать.',
        'vi-VN': 'Gửi tin nhắn: tin nhắn gửi tới khung bị hết thời gian chờ khi backend bị nghẽn giờ được gửi lại (phần đã nhập sẽ không bị gõ hai lần) và chỉ báo lỗi sau vài lần thử nữa; thông báo gửi thất bại trong cuộc trò chuyện nêu rõ khung nào và có nút gửi lại. Danh bạ, vị trí, địa điểm và nhãn dán gửi từ Telegram giờ tới khung dưới dạng một dòng văn bản, còn các loại khung không nhận được (bình chọn, xúc xắc, tin story, v.v.) sẽ được trả lời trong cuộc trò chuyện là không hỗ trợ và chưa gửi tới khung, thay vì biến mất không một lời.',
      },
      {
        'zh-TW': 'Navide 工具連線：原本連上、後來斷掉的 Navide 工具連線現在也會被偵測到，跟「從沒連上」一樣顯示徽章與通知（已綁定的聊天也會收到）。Claude 分格閒置時，按「重連」會先在分格裡執行 /mcp reconnect navide 原地接回，接不回才重建分格。後端處理 Navide 工具的部分也改用自己的事件迴圈，分格輸出很多時比較不會被拖慢。',
        'en-US': 'Navide tools: a pane whose Navide tool connection worked and then dropped is now noticed too, with the same badge and notification as a pane that never connected (bound chats are told as well). On an idle Claude pane, Reconnect first runs /mcp reconnect navide in the pane to reconnect in place, and rebuilds the pane only if that does not work. The backend now serves Navide tools on an event loop of its own, so heavy pane output is less likely to slow them down.',
        'ja-JP': 'Navide ツール：いったんつながった Navide ツールの接続が切れた場合も検知するようになり、一度もつながらなかったときと同じバッジと通知を出します（連携中のチャットにも届きます）。アイドル中の Claude ペインでは、「再接続」がまずペイン内で /mcp reconnect navide を実行してその場でつなぎ直し、それでもつながらないときだけペインを作り直します。バックエンドは Navide ツールを専用のイベントループで処理するようになり、ペインの出力が多いときでも遅くなりにくくなりました。',
        'zh-CN': 'Navide 工具连接：原本连上、后来断掉的 Navide 工具连接现在也会被检测到，跟“从没连上”一样显示徽章与通知（已绑定的聊天也会收到）。Claude 分格空闲时，点“重连”会先在分格里执行 /mcp reconnect navide 原地接回，接不回才重建分格。后端处理 Navide 工具的部分也改用自己的事件循环，分格输出很多时比较不会被拖慢。',
        'ko-KR': 'Navide 도구: 연결되었다가 끊긴 Navide 도구 연결도 이제 감지하여, 한 번도 연결되지 않은 경우와 같은 배지와 알림을 표시합니다(연결된 채팅에도 알림). 유휴 상태의 Claude 패널에서는 "다시 연결"이 먼저 패널 안에서 /mcp reconnect navide를 실행해 그 자리에서 다시 연결하고, 그래도 안 될 때만 패널을 다시 만듭니다. 백엔드는 이제 Navide 도구를 전용 이벤트 루프에서 처리하므로 패널 출력이 많아도 느려질 가능성이 줄었습니다.',
        'es-ES': 'Herramientas de Navide: un panel cuya conexión a las herramientas de Navide funcionaba y luego se cortó ahora también se detecta, con la misma insignia y notificación que un panel que nunca se conectó (también se avisa a los chats vinculados). En un panel de Claude inactivo, Reconectar primero ejecuta /mcp reconnect navide en el panel para reconectar en el sitio, y solo reconstruye el panel si eso no funciona. El backend atiende ahora las herramientas de Navide en un bucle de eventos propio, así que es menos probable que mucha salida de los paneles las ralentice.',
        'fr-FR': 'Outils Navide : un panneau dont la connexion aux outils Navide fonctionnait puis s’est coupée est maintenant détecté lui aussi, avec le même badge et la même notification qu’un panneau jamais connecté (les discussions liées sont aussi prévenues). Sur un panneau Claude inactif, Reconnecter lance d’abord /mcp reconnect navide dans le panneau pour se reconnecter sur place, et ne reconstruit le panneau que si cela ne suffit pas. Le backend sert désormais les outils Navide sur sa propre boucle d’événements : une sortie abondante des panneaux risque moins de les ralentir.',
        'de-DE': 'Navide-Tools: Ein Bereich, dessen Verbindung zu den Navide-Tools bestand und dann abbrach, wird jetzt ebenfalls erkannt, mit demselben Abzeichen und derselben Benachrichtigung wie ein Bereich, der nie verbunden war (verknüpfte Chats erfahren es auch). In einem untätigen Claude-Bereich führt Neu verbinden zuerst /mcp reconnect navide im Bereich aus, um sich an Ort und Stelle neu zu verbinden, und baut den Bereich nur neu auf, wenn das nicht klappt. Das Backend bedient die Navide-Tools jetzt in einer eigenen Ereignisschleife, sodass viel Ausgabe aus Bereichen sie seltener ausbremst.',
        'pt-BR': 'Ferramentas do Navide: um painel cuja conexão com as ferramentas do Navide funcionava e depois caiu agora também é detectado, com o mesmo selo e a mesma notificação de um painel que nunca conectou (os chats vinculados também são avisados). Em um painel do Claude ocioso, Reconectar primeiro executa /mcp reconnect navide no painel para reconectar no lugar, e só reconstrói o painel se isso não funcionar. O backend agora atende as ferramentas do Navide em um loop de eventos próprio, então muita saída dos painéis tem menos chance de deixá-las lentas.',
        'ru-RU': 'Инструменты Navide: панель, у которой подключение к инструментам Navide работало, а потом оборвалось, теперь тоже обнаруживается — с тем же значком и уведомлением, что и панель, которая так и не подключилась (привязанные чаты тоже получают сообщение). В бездействующей панели Claude «Переподключить» сначала выполняет в панели /mcp reconnect navide, чтобы переподключиться на месте, и пересоздаёт панель, только если это не помогло. Бэкенд теперь обслуживает инструменты Navide в собственном цикле событий, поэтому обильный вывод панелей реже их замедляет.',
        'vi-VN': 'Công cụ Navide: khung có kết nối công cụ Navide từng hoạt động rồi bị đứt giờ cũng được phát hiện, với cùng huy hiệu và thông báo như khung chưa từng kết nối (các cuộc trò chuyện đã liên kết cũng được báo). Ở khung Claude đang rảnh, Kết nối lại sẽ chạy /mcp reconnect navide trong khung để kết nối lại ngay tại chỗ trước, và chỉ dựng lại khung nếu cách đó không được. Backend giờ phục vụ công cụ Navide trên vòng lặp sự kiện riêng, nên khi các khung xuất nhiều nội dung thì công cụ ít bị chậm hơn.',
      },
      {
        'zh-TW': '帳號順序：在「設定 → 帳號」的左側清單拖拉帳號就能排序（內建的 Default 也一起排）；自動切換會照這個順序，挑第一個沒在使用、已登入、還有額度的帳號。沒排過順序時照舊依剩餘額度挑；API key 帳號仍排在所有訂閱帳號之後。用量徽章的帳號清單與 Telegram 的 /account 選單也照這個順序。',
        'en-US': 'Account order: drag accounts in the list on the left of Settings → Accounts to rank them (the built-in Default included). Automatic switching then picks the first account in that order that is not in use, is signed in and has quota left. Without an order it picks by remaining quota as before, and API key accounts still come after every subscription account. The usage badge’s account list and the Telegram /account menu follow the same order.',
        'ja-JP': 'アカウントの順番：「設定 → アカウント」の左側の一覧でアカウントをドラッグすると順番を決められます（組み込みの Default も含みます）。自動切り替えはこの順番で、使用中でなく、サインイン済みで、利用枠が残っている最初のアカウントを選びます。順番を決めていなければ、これまでどおり残りの利用枠で選びます。API キーのアカウントは引き続きすべてのサブスクリプションのアカウントの後です。利用状況バッジのアカウント一覧と Telegram の /account メニューも同じ順番になります。',
        'zh-CN': '账号顺序：在“设置 → 账号”的左侧列表拖动账号就能排序（内置的 Default 也一起排）；自动切换会按这个顺序，挑第一个没在使用、已登录、还有额度的账号。没排过顺序时照旧按剩余额度挑；API key 账号仍排在所有订阅账号之后。用量徽章的账号列表与 Telegram 的 /account 菜单也按这个顺序。',
        'ko-KR': '계정 순서: 설정 → 계정 왼쪽 목록에서 계정을 끌어 순서를 정할 수 있습니다(기본 제공 Default 포함). 자동 전환은 이 순서대로 사용 중이 아니고, 로그인되어 있고, 사용량이 남은 첫 번째 계정을 고릅니다. 순서를 정하지 않았다면 이전처럼 남은 사용량으로 고르며, API 키 계정은 여전히 모든 구독 계정 뒤에 옵니다. 사용량 배지의 계정 목록과 Telegram /account 메뉴도 같은 순서를 따릅니다.',
        'es-ES': 'Orden de cuentas: arrastra las cuentas en la lista de la izquierda de Ajustes → Cuentas para ordenarlas (incluida la Default integrada). El cambio automático elige entonces la primera cuenta de ese orden que no esté en uso, tenga la sesión iniciada y le quede cuota. Sin un orden, elige por la cuota restante como antes, y las cuentas con clave de API siguen yendo después de todas las cuentas de suscripción. La lista de cuentas de la insignia de uso y el menú /account de Telegram siguen el mismo orden.',
        'fr-FR': 'Ordre des comptes : faites glisser les comptes dans la liste à gauche de Paramètres → Comptes pour les classer (le compte Default intégré compris). Le basculement automatique choisit alors le premier compte de cet ordre qui n’est pas utilisé, est connecté et a encore du quota. Sans ordre, il choisit selon le quota restant comme avant, et les comptes à clé API passent toujours après tous les comptes d’abonnement. La liste des comptes du badge d’utilisation et le menu /account de Telegram suivent le même ordre.',
        'de-DE': 'Kontenreihenfolge: Ziehen Sie Konten in der Liste links unter Einstellungen → Konten, um sie zu ordnen (das integrierte Default eingeschlossen). Der automatische Wechsel wählt dann das erste Konto in dieser Reihenfolge, das nicht in Gebrauch, angemeldet und mit verbleibendem Kontingent ist. Ohne Reihenfolge wählt er wie bisher nach verbleibendem Kontingent, und API-Schlüssel-Konten kommen weiterhin nach allen Abo-Konten. Die Kontenliste des Nutzungsabzeichens und das Telegram-Menü /account folgen derselben Reihenfolge.',
        'pt-BR': 'Ordem das contas: arraste as contas na lista à esquerda de Configurações → Contas para ordená-las (incluindo a Default integrada). A troca automática então escolhe a primeira conta dessa ordem que não está em uso, está conectada e ainda tem cota. Sem uma ordem, escolhe pela cota restante como antes, e as contas com chave de API continuam depois de todas as contas de assinatura. A lista de contas do selo de uso e o menu /account do Telegram seguem a mesma ordem.',
        'ru-RU': 'Порядок аккаунтов: перетаскивайте аккаунты в списке слева в «Настройки → Аккаунты», чтобы упорядочить их (встроенный Default тоже). Автоматическое переключение выбирает первый аккаунт в этом порядке, который не используется, в который выполнен вход и у которого остался лимит. Без заданного порядка выбор, как и раньше, идёт по оставшемуся лимиту, а аккаунты с API-ключом по-прежнему идут после всех аккаунтов с подпиской. Список аккаунтов в значке использования и меню /account в Telegram следуют тому же порядку.',
        'vi-VN': 'Thứ tự tài khoản: kéo tài khoản trong danh sách bên trái của Cài đặt → Tài khoản để sắp xếp (kể cả Default có sẵn). Tự động chuyển sẽ chọn tài khoản đầu tiên theo thứ tự đó mà không đang được dùng, đã đăng nhập và còn hạn mức. Khi chưa sắp xếp, nó chọn theo hạn mức còn lại như trước, và tài khoản khóa API vẫn đứng sau mọi tài khoản thuê bao. Danh sách tài khoản của huy hiệu sử dụng và menu /account của Telegram cũng theo cùng thứ tự.',
      },
      {
        'zh-TW': '權限略過：CLI 分格如果啟動時沒有帶略過權限的旗標，標題列會顯示「需核准」，滑過可看原因與修正方式（檢查「設定 → 權限略過」後重建分格）；有帶旗標的分格會在狀態提示裡註明。',
        'en-US': 'Permission bypass: a CLI pane launched without its permission-bypass flag shows "Asks approval" in its header; hover it to see why and how to fix it (check Settings → Permission bypass, then rebuild the pane). A pane launched with the flag says so in its status tooltip.',
        'ja-JP': '権限のスキップ：権限スキップのフラグなしで起動した CLI ペインは、タイトルバーに「承認が必要」と表示されます。ポインターを合わせると理由と直し方（「設定 → 権限のスキップ」を確認してペインを作り直す）が出ます。フラグ付きで起動したペインは、状態のツールチップにその旨が表示されます。',
        'zh-CN': '权限跳过：CLI 分格如果启动时没有带跳过权限的标志，标题栏会显示“需审批”，悬停可看原因与修正方式（检查“设置 → 权限跳过”后重建分格）；带了标志的分格会在状态提示里注明。',
        'ko-KR': '권한 우회: 권한 우회 플래그 없이 시작된 CLI 패널은 제목 표시줄에 "승인 필요"가 표시되며, 마우스를 올리면 이유와 해결 방법(설정 → 권한 우회를 확인한 뒤 패널 다시 만들기)이 나옵니다. 플래그와 함께 시작된 패널은 상태 도움말에 그렇게 표시됩니다.',
        'es-ES': 'Omisión de permisos: un panel de CLI iniciado sin su indicador de omisión de permisos muestra «Pide aprobación» en su cabecera; pasa el puntero por encima para ver por qué y cómo arreglarlo (revisa Ajustes → Omisión de permisos y reconstruye el panel). Un panel iniciado con el indicador lo dice en su descripción de estado.',
        'fr-FR': 'Contournement des autorisations : un panneau CLI lancé sans son option de contournement des autorisations affiche « Demande l\'accord » dans son en-tête ; survolez-le pour voir pourquoi et comment corriger (vérifiez Paramètres → Contournement des autorisations, puis reconstruisez le panneau). Un panneau lancé avec l’option l’indique dans l’info-bulle de son état.',
        'de-DE': 'Berechtigungen überspringen: Ein CLI-Bereich, der ohne sein Flag zum Überspringen der Berechtigungen gestartet wurde, zeigt „Fragt nach“ in seiner Kopfzeile; fahren Sie darüber, um Grund und Abhilfe zu sehen (Einstellungen → Berechtigungen überspringen prüfen, dann den Bereich neu aufbauen). Ein mit dem Flag gestarteter Bereich sagt das in seinem Status-Tooltip.',
        'pt-BR': 'Ignorar permissões: um painel de CLI iniciado sem a flag de ignorar permissões mostra "Pede aprovação" no cabeçalho; passe o mouse para ver o motivo e como corrigir (confira Configurações → Ignorar permissões e reconstrua o painel). Um painel iniciado com a flag diz isso na dica de status.',
        'ru-RU': 'Пропуск разрешений: панель CLI, запущенная без флага пропуска разрешений, показывает в заголовке «Запрашивает одобрение»; наведите указатель, чтобы увидеть причину и как исправить (проверьте «Настройки → Пропуск разрешений» и пересоздайте панель). Панель, запущенная с флагом, сообщает об этом во всплывающей подсказке состояния.',
        'vi-VN': 'Bỏ qua quyền: khung CLI khởi động mà không có cờ bỏ qua quyền sẽ hiện "Cần phê duyệt" trên thanh tiêu đề; di chuột lên để xem lý do và cách sửa (kiểm tra Cài đặt → Bỏ qua quyền rồi dựng lại khung). Khung khởi động có cờ sẽ ghi rõ điều đó trong chú thích trạng thái.',
      },
      {
        'zh-TW': '新增 Telegram bot：「一鍵建立新 bot」按鈕現在常駐在 Channels 的 Telegram 群組標題列，只要有已開啟 Bot Management Mode 的 bot 就看得到，不再因為 bot 重新連線而消失；bot 斷線時按鈕仍在、呈停用，並提示 bot 連回後就能使用。建立流程本身沒變。',
        'en-US': 'New Telegram bots: "Create a New Bot" now sits in the Telegram group header in Channels whenever a bot with Bot Management Mode is set up, instead of disappearing each time the bot reconnects. While that bot is offline the button stays, disabled, with a note that it is available again once the bot reconnects. The create flow itself is unchanged.',
        'ja-JP': 'Telegram bot の新規作成：「新しい bot を作成」ボタンは、Bot Management Mode を有効にした bot があれば Channels の Telegram グループの見出しに常に表示され、bot が再接続するたびに消えることはなくなりました。その bot がオフラインの間もボタンは無効の状態で残り、bot が再接続すれば使えると案内します。作成の手順そのものは変わりません。',
        'zh-CN': '新增 Telegram bot：“一键创建新 bot”按钮现在常驻在 Channels 的 Telegram 分组标题栏，只要有已开启 Bot Management Mode 的 bot 就看得到，不再因为 bot 重新连接而消失；bot 断线时按钮仍在、呈停用，并提示 bot 连回后就能使用。创建流程本身没变。',
        'ko-KR': '새 Telegram bot: "새 bot 만들기" 버튼이 이제 Bot Management Mode를 켠 bot이 있으면 Channels의 Telegram 그룹 머리글에 항상 표시되어, bot이 다시 연결될 때마다 사라지지 않습니다. 그 bot이 오프라인인 동안에도 버튼은 비활성 상태로 남아 bot이 다시 연결되면 사용할 수 있다고 알려 줍니다. 만드는 과정 자체는 그대로입니다.',
        'es-ES': 'Nuevos bots de Telegram: «Crear un bot nuevo» está ahora en la cabecera del grupo de Telegram en Channels siempre que haya un bot con Bot Management Mode, en vez de desaparecer cada vez que el bot se reconecta. Mientras ese bot está desconectado, el botón sigue ahí, desactivado, con una nota de que volverá a estar disponible cuando el bot se reconecte. El proceso de creación no cambia.',
        'fr-FR': 'Nouveaux bots Telegram : « Créer un bot » figure désormais dans l’en-tête du groupe Telegram de Channels dès qu’un bot a le Bot Management Mode, au lieu de disparaître à chaque reconnexion du bot. Tant que ce bot est hors ligne, le bouton reste là, désactivé, avec une note indiquant qu’il sera de nouveau disponible quand le bot se reconnectera. La création elle-même ne change pas.',
        'de-DE': 'Neue Telegram-Bots: „Neuen Bot erstellen“ steht jetzt in der Kopfzeile der Telegram-Gruppe unter Channels, sobald ein Bot mit Bot Management Mode eingerichtet ist, statt bei jeder Neuverbindung des Bots zu verschwinden. Solange dieser Bot offline ist, bleibt die Schaltfläche deaktiviert stehen, mit dem Hinweis, dass sie wieder verfügbar ist, sobald der Bot sich neu verbindet. Das Erstellen selbst ist unverändert.',
        'pt-BR': 'Novos bots do Telegram: "Criar um novo bot" agora fica no cabeçalho do grupo do Telegram em Channels sempre que houver um bot com Bot Management Mode, em vez de sumir toda vez que o bot reconecta. Enquanto esse bot está offline, o botão continua lá, desativado, com um aviso de que volta a funcionar quando o bot reconectar. O fluxo de criação não muda.',
        'ru-RU': 'Новые боты Telegram: кнопка «Создать новый bot» теперь стоит в заголовке группы Telegram в Channels, если настроен bot с Bot Management Mode, и не исчезает при каждом переподключении бота. Пока этот bot не в сети, кнопка остаётся неактивной с пояснением, что она снова заработает, когда bot переподключится. Сам процесс создания не изменился.',
        'vi-VN': 'Bot Telegram mới: nút "Tạo bot mới" giờ nằm ở tiêu đề nhóm Telegram trong Channels khi có bot đã bật Bot Management Mode, thay vì biến mất mỗi lần bot kết nối lại. Khi bot đó ngoại tuyến, nút vẫn còn nhưng bị vô hiệu hóa, kèm ghi chú rằng nút sẽ dùng lại được khi bot kết nối lại. Quy trình tạo bot không đổi.',
      },
      {
        'zh-TW': '遠端容器分格（實驗功能，預設關閉）：到「設定 → 一般 → 實驗功能」打開後，＋選單會多一個入口，可以透過 SSH 把 Claude 或 Codex 分格開在另一台電腦的 Docker 容器裡，第一次要在容器內登入。目前限制：這種分格不參與帳號切換與額度自動切換、不顯示 token 統計，重連會開新的對話。',
        'en-US': 'Remote container panes (experimental, off by default): turn them on in Settings → General → Experimental features and the ＋ menu gains an entry that opens a Claude or Codex pane inside a Docker container on another computer over SSH; the first time, you sign in inside the container. For now these panes take no part in account switching or automatic quota failover, show no token statistics, and Reconnect starts a new conversation.',
        'ja-JP': 'リモートコンテナのペイン（試験的、既定ではオフ）：「設定 → 一般 → 実験的な機能」でオンにすると ＋ メニューに入口が増え、SSH 経由で別のコンピューターの Docker コンテナ内に Claude や Codex のペインを開けます。初回はコンテナ内でサインインします。現時点では、このペインはアカウント切り替えと利用枠の自動切り替えの対象外で、トークン統計も表示されず、「再接続」は新しい会話を始めます。',
        'zh-CN': '远程容器分格（实验功能，默认关闭）：到“设置 → 一般 → 实验功能”打开后，＋菜单会多一个入口，可以通过 SSH 把 Claude 或 Codex 分格开在另一台电脑的 Docker 容器里，第一次要在容器内登录。目前限制：这种分格不参与账号切换与额度自动切换、不显示 token 统计，重连会开新的对话。',
        'ko-KR': '원격 컨테이너 패널(실험 기능, 기본값 꺼짐): 설정 → 일반 → 실험 기능에서 켜면 ＋ 메뉴에 항목이 생겨, SSH를 통해 다른 컴퓨터의 Docker 컨테이너 안에 Claude 또는 Codex 패널을 열 수 있습니다. 처음에는 컨테이너 안에서 로그인합니다. 현재 이 패널은 계정 전환과 사용량 자동 전환에 참여하지 않고, 토큰 통계를 표시하지 않으며, "다시 연결"하면 새 대화가 시작됩니다.',
        'es-ES': 'Paneles de contenedor remoto (experimental, desactivado por defecto): actívalos en Ajustes → General → Funciones experimentales y el menú ＋ gana una entrada que abre un panel de Claude o Codex dentro de un contenedor Docker de otro ordenador por SSH; la primera vez inicias sesión dentro del contenedor. Por ahora estos paneles no participan en el cambio de cuenta ni en el cambio automático por cuota, no muestran estadísticas de tokens, y Reconectar empieza una conversación nueva.',
        'fr-FR': 'Panneaux de conteneur distant (expérimental, désactivé par défaut) : activez-les dans Paramètres → Général → Fonctions expérimentales et le menu ＋ gagne une entrée qui ouvre un panneau Claude ou Codex dans un conteneur Docker d’un autre ordinateur via SSH ; la première fois, vous vous connectez dans le conteneur. Pour l’instant, ces panneaux ne participent ni au changement de compte ni au basculement automatique selon le quota, n’affichent pas de statistiques de tokens, et Reconnecter démarre une nouvelle conversation.',
        'de-DE': 'Remote-Container-Bereiche (experimentell, standardmäßig aus): Schalten Sie sie unter Einstellungen → Allgemein → Experimentelle Funktionen ein, dann bekommt das ＋-Menü einen Eintrag, der einen Claude- oder Codex-Bereich per SSH in einem Docker-Container auf einem anderen Computer öffnet; beim ersten Mal melden Sie sich im Container an. Vorerst nehmen diese Bereiche nicht am Kontowechsel oder am automatischen Kontingentwechsel teil, zeigen keine Token-Statistiken, und Neu verbinden beginnt eine neue Unterhaltung.',
        'pt-BR': 'Painéis de contêiner remoto (experimental, desativado por padrão): ative em Configurações → Geral → Recursos experimentais e o menu ＋ ganha uma entrada que abre um painel do Claude ou do Codex dentro de um contêiner Docker em outro computador via SSH; na primeira vez, você faz login dentro do contêiner. Por enquanto, esses painéis não participam da troca de conta nem da troca automática por cota, não mostram estatísticas de tokens, e Reconectar inicia uma nova conversa.',
        'ru-RU': 'Панели удалённого контейнера (экспериментально, по умолчанию выключены): включите их в «Настройки → Общие → Экспериментальные функции», и в меню ＋ появится пункт, который открывает панель Claude или Codex внутри Docker-контейнера на другом компьютере через SSH; в первый раз нужно войти в аккаунт внутри контейнера. Пока такие панели не участвуют в переключении аккаунтов и автоматическом переключении по лимиту, не показывают статистику токенов, а «Переподключить» начинает новый разговор.',
        'vi-VN': 'Khung container từ xa (thử nghiệm, mặc định tắt): bật trong Cài đặt → Chung → Tính năng thử nghiệm, menu ＋ sẽ có thêm mục mở khung Claude hoặc Codex bên trong một container Docker trên máy tính khác qua SSH; lần đầu bạn đăng nhập bên trong container. Hiện tại các khung này không tham gia chuyển tài khoản hay tự động chuyển khi hết hạn mức, không hiển thị thống kê token, và Kết nối lại sẽ bắt đầu một cuộc trò chuyện mới.',
      },
      {
        'zh-TW': '上線紀錄（Shipped Log，第一版）：新的內建外掛。agent 在變更上線後用 ship_log_record 記一筆，查詢時會和部署分支的提交與標籤合併成一份清單；在已綁定的聊天輸入 /shipped（可接 today、yesterday、7d 或時間）就能查，不必叫醒分格。看起來含有密鑰的內容會被拒絕記錄，聊天裡會遮住認得出來的密鑰，email 只顯示一部分。紀錄存在工作區自己的資料庫；在聊天查詢時，結果會送到那個聊天。',
        'en-US': 'Shipped Log (first version): a new built-in plugin. Agents record a change once it is live with ship_log_record, and a report merges those entries with the deploy branch’s commits and tags into one list. In a bound chat, /shipped (optionally today, yesterday, 7d or a time) answers without waking a pane. An entry that looks like it carries a secret is refused, and in the chat, secrets that are recognized are masked and email addresses are shown only in part. The log is kept in the workspace’s own database; when you ask from a chat, the result is sent to that chat.',
        'ja-JP': 'Shipped Log（最初の版）：新しい組み込みプラグインです。変更が本番に出たら agent が ship_log_record で記録し、レポートではそれをデプロイ用ブランチのコミットやタグと合わせて 1 つの一覧にします。連携中のチャットで /shipped（today、yesterday、7d、時刻を指定可）と送ると、ペインを起こさずに答えます。シークレットらしき内容は記録を拒否し、チャットでは認識できたシークレットを伏せ、メールアドレスは一部だけを表示します。記録はワークスペース自身のデータベースに保存され、チャットから照会すると結果はそのチャットに送られます。',
        'zh-CN': '上线记录（Shipped Log，第一版）：新的内置插件。agent 在变更上线后用 ship_log_record 记一笔，查询时会和部署分支的提交与标签合并成一份清单；在已绑定的聊天输入 /shipped（可接 today、yesterday、7d 或时间）就能查，不必唤醒分格。看起来含有密钥的内容会被拒绝记录，聊天里会遮住认得出来的密钥，email 只显示一部分。记录存在工作区自己的数据库；在聊天查询时，结果会发到那个聊天。',
        'ko-KR': 'Shipped Log(첫 버전): 새 기본 제공 플러그인입니다. 변경이 실제로 반영되면 agent가 ship_log_record로 기록하고, 보고서는 이를 배포 브랜치의 커밋·태그와 합쳐 하나의 목록으로 보여 줍니다. 연결된 채팅에서 /shipped(today, yesterday, 7d 또는 시각 지정 가능)를 보내면 패널을 깨우지 않고 답합니다. 비밀 값처럼 보이는 항목은 기록을 거부하고, 채팅에서는 알아볼 수 있는 비밀 값을 가리고 이메일 주소는 일부만 보여 줍니다. 기록은 작업 공간 자체 데이터베이스에 저장되며, 채팅에서 조회하면 결과가 그 채팅으로 전송됩니다.',
        'es-ES': 'Shipped Log (primera versión): un nuevo plugin integrado. Los agentes registran un cambio cuando ya está en producción con ship_log_record, y un informe une esas entradas con los commits y etiquetas de la rama de despliegue en una sola lista. En un chat vinculado, /shipped (opcionalmente today, yesterday, 7d o una hora) responde sin despertar ningún panel. Una entrada que parece llevar un secreto se rechaza, y en el chat se ocultan los secretos que se reconocen y los correos se muestran solo en parte. El registro se guarda en la base de datos del propio espacio de trabajo; si preguntas desde un chat, el resultado se envía a ese chat.',
        'fr-FR': 'Shipped Log (première version) : un nouveau plugin intégré. Les agents consignent un changement une fois en production avec ship_log_record, et un rapport fusionne ces entrées avec les commits et les tags de la branche de déploiement en une seule liste. Dans une discussion liée, /shipped (avec en option today, yesterday, 7d ou une heure) répond sans réveiller de panneau. Une entrée qui semble contenir un secret est refusée, et dans la discussion, les secrets reconnus sont masqués et les adresses e-mail ne s’affichent qu’en partie. Le journal est conservé dans la base de données de l’espace de travail ; si vous le consultez depuis une discussion, le résultat est envoyé à cette discussion.',
        'de-DE': 'Shipped Log (erste Version): ein neues integriertes Plugin. Agents erfassen eine Änderung, sobald sie live ist, mit ship_log_record, und ein Bericht führt diese Einträge mit den Commits und Tags des Deploy-Branches zu einer Liste zusammen. In einem verknüpften Chat antwortet /shipped (optional mit today, yesterday, 7d oder einem Zeitpunkt), ohne einen Bereich zu wecken. Ein Eintrag, der nach einem Geheimnis aussieht, wird abgelehnt, und im Chat werden erkannte Geheimnisse maskiert und E-Mail-Adressen nur teilweise angezeigt. Das Protokoll liegt in der eigenen Datenbank des Arbeitsbereichs; bei einer Abfrage aus einem Chat wird das Ergebnis an diesen Chat gesendet.',
        'pt-BR': 'Shipped Log (primeira versão): um novo plugin integrado. Os agentes registram uma mudança assim que ela vai ao ar com ship_log_record, e um relatório junta essas entradas com os commits e tags do branch de deploy em uma lista só. Em um chat vinculado, /shipped (opcionalmente today, yesterday, 7d ou um horário) responde sem acordar nenhum painel. Uma entrada que parece conter um segredo é recusada, e no chat os segredos reconhecidos são mascarados e os e-mails aparecem só em parte. O registro fica no banco de dados do próprio espaço de trabalho; quando você consulta por um chat, o resultado é enviado a esse chat.',
        'ru-RU': 'Shipped Log (первая версия): новый встроенный плагин. Агенты записывают изменение после выхода в работу с помощью ship_log_record, а отчёт объединяет эти записи с коммитами и тегами ветки развёртывания в один список. В привязанном чате /shipped (по желанию с today, yesterday, 7d или временем) отвечает, не будя панель. Запись, похожая на содержащую секрет, отклоняется, а в чате распознанные секреты маскируются и адреса почты показываются лишь частично. Журнал хранится в собственной базе данных рабочей области; при запросе из чата результат отправляется в этот чат.',
        'vi-VN': 'Shipped Log (phiên bản đầu): một plugin tích hợp mới. Agent ghi lại thay đổi khi đã lên môi trường thật bằng ship_log_record, và báo cáo gộp các mục đó với commit và tag của nhánh triển khai thành một danh sách. Trong cuộc trò chuyện đã liên kết, /shipped (có thể kèm today, yesterday, 7d hoặc một thời điểm) trả lời mà không cần đánh thức khung nào. Mục trông như chứa bí mật sẽ bị từ chối, và trong cuộc trò chuyện, bí mật nhận ra được sẽ được che, còn địa chỉ email chỉ hiện một phần. Nhật ký nằm trong cơ sở dữ liệu riêng của không gian làm việc; khi bạn tra cứu từ một cuộc trò chuyện, kết quả được gửi tới cuộc trò chuyện đó.',
      },
      {
        'zh-TW': 'Navide Guard：0.2.43 列為尚未涵蓋的幾種寫法，現在也會先問你：用參數展開（例如 ${P:-x}、${P%…}）湊出的憑證路徑、包在 timeout、nice 或 env -u 裡讀取過長變數的指令、經 xargs 傳下去的憑證路徑，以及用 curl --data-binary @- < 檔案這類標準輸入方式上傳憑證（標成「上傳憑證」）。終端機的允許前綴也不再讓一行指令讀到憑證檔。',
        'en-US': 'Navide Guard: the forms 0.2.43 listed as not covered now ask first too: credential paths built with parameter expansions (such as ${P:-x} and ${P%…}), readers wrapped in timeout, nice or env -u given a variable too long to follow, credential paths handed on through xargs, and credentials uploaded from standard input such as curl --data-binary @- < file (marked as a credential upload). A terminal allow prefix no longer lets a line read a credential file.',
        'ja-JP': 'Navide Guard：0.2.43 で未対応としていた書き方も、先に確認を求めるようになりました。パラメーター展開（${P:-x}、${P%…} など）で組み立てた認証情報のパス、timeout・nice・env -u で包んで長すぎる変数を読むコマンド、xargs で渡される認証情報のパス、curl --data-binary @- < ファイル のように標準入力から送る認証情報（「認証情報の送信」として扱います）です。ターミナルの許可プレフィックスがあっても、1 行で認証情報ファイルを読むことはできなくなりました。',
        'zh-CN': 'Navide Guard：0.2.43 列为尚未覆盖的几种写法，现在也会先问你：用参数展开（例如 ${P:-x}、${P%…}）拼出的凭据路径、包在 timeout、nice 或 env -u 里读取过长变量的命令、经 xargs 传下去的凭据路径，以及用 curl --data-binary @- < 文件这类标准输入方式上传凭据（标为“上传凭据”）。终端的允许前缀也不再让一行命令读到凭据文件。',
        'ko-KR': 'Navide Guard: 0.2.43에서 아직 다루지 않는다고 밝혔던 형태도 이제 먼저 묻습니다. 매개변수 확장(예: ${P:-x}, ${P%…})으로 만든 자격 증명 경로, timeout·nice·env -u로 감싸 너무 긴 변수를 읽는 명령, xargs로 넘겨지는 자격 증명 경로, curl --data-binary @- < 파일처럼 표준 입력으로 자격 증명을 업로드하는 경우(자격 증명 업로드로 표시)입니다. 터미널 허용 접두사가 있어도 한 줄로 자격 증명 파일을 읽을 수 없습니다.',
        'es-ES': 'Navide Guard: las formas que la 0.2.43 indicaba como no cubiertas ahora también preguntan primero: rutas de credenciales construidas con expansiones de parámetros (como ${P:-x} y ${P%…}), lectores envueltos en timeout, nice o env -u con una variable demasiado larga para seguirla, rutas de credenciales pasadas por xargs, y credenciales subidas desde la entrada estándar como curl --data-binary @- < archivo (marcadas como subida de credenciales). Un prefijo permitido del terminal ya no deja que una línea lea un archivo de credenciales.',
        'fr-FR': 'Navide Guard : les formes que la 0.2.43 signalait comme non couvertes demandent maintenant aussi d’abord : chemins d’identifiants construits par expansion de paramètres (comme ${P:-x} et ${P%…}), lecteurs enveloppés dans timeout, nice ou env -u avec une variable trop longue à suivre, chemins d’identifiants transmis via xargs, et identifiants envoyés depuis l’entrée standard comme curl --data-binary @- < fichier (signalés comme un envoi d’identifiants). Un préfixe autorisé du terminal ne permet plus à une ligne de lire un fichier d’identifiants.',
        'de-DE': 'Navide Guard: Die Formen, die 0.2.43 als nicht abgedeckt aufführte, fragen jetzt ebenfalls zuerst: Pfade zu Zugangsdaten aus Parameterexpansionen (etwa ${P:-x} und ${P%…}), in timeout, nice oder env -u verpackte Leser mit einer zu langen Variable, über xargs weitergereichte Pfade zu Zugangsdaten und Zugangsdaten, die über die Standardeingabe hochgeladen werden, etwa curl --data-binary @- < Datei (als Hochladen von Zugangsdaten markiert). Ein erlaubtes Terminal-Präfix lässt eine Zeile keine Datei mit Zugangsdaten mehr lesen.',
        'pt-BR': 'Navide Guard: as formas que a 0.2.43 listava como não cobertas agora também perguntam antes: caminhos de credenciais montados com expansões de parâmetro (como ${P:-x} e ${P%…}), leitores envolvidos em timeout, nice ou env -u com uma variável longa demais para acompanhar, caminhos de credenciais repassados por xargs, e credenciais enviadas pela entrada padrão como curl --data-binary @- < arquivo (marcadas como envio de credenciais). Um prefixo permitido do terminal não deixa mais uma linha ler um arquivo de credenciais.',
        'ru-RU': 'Navide Guard: формы, которые 0.2.43 называла неохваченными, теперь тоже сначала требуют подтверждения: пути к учётным данным, собранные через раскрытие параметров (например, ${P:-x} и ${P%…}), чтение через timeout, nice или env -u с переменной, слишком длинной для отслеживания, пути к учётным данным, переданные через xargs, и выгрузка учётных данных из стандартного ввода вроде curl --data-binary @- < файл (отмечается как выгрузка учётных данных). Разрешённый префикс терминала больше не позволяет строке прочитать файл с учётными данными.',
        'vi-VN': 'Navide Guard: các dạng mà 0.2.43 ghi là chưa bao quát giờ cũng hỏi trước: đường dẫn thông tin xác thực ghép bằng mở rộng tham số (như ${P:-x} và ${P%…}), lệnh đọc bọc trong timeout, nice hoặc env -u với biến quá dài để theo dõi, đường dẫn thông tin xác thực chuyển tiếp qua xargs, và thông tin xác thực tải lên từ đầu vào chuẩn như curl --data-binary @- < tệp (được đánh dấu là tải thông tin xác thực lên). Tiền tố cho phép của terminal không còn để một dòng lệnh đọc tệp thông tin xác thực.',
      },
      {
        'zh-TW': '修正：Claude 與 Codex 分格的 token 統計改成逐段讀取對話紀錄，讀很長的紀錄時記憶體用量大幅降低；App 收到結束訊號（SIGTERM）時會直接正常結束，不再卡在「確定要結束嗎」，下次啟動也不會被當成當機；帳號跟隨切換對話框裡被截斷的分格名稱，滑過會顯示全名。',
        'en-US': 'Fixes: token statistics for Claude and Codex panes now read the transcript piece by piece, using far less memory on long transcripts; the app quits normally on a termination signal (SIGTERM) instead of stopping at the quit confirmation, so the next launch no longer treats it as a crash; and a cut-off pane name in the follow-switch dialog shows in full on hover.',
        'ja-JP': '修正：Claude と Codex のペインのトークン統計は会話記録を少しずつ読むようになり、長い記録でもメモリの使用量が大きく減りました。終了シグナル（SIGTERM）を受けたアプリは終了確認で止まらずに普通に終了し、次の起動でクラッシュ扱いされなくなりました。アカウントの追従切り替えダイアログで途切れたペイン名は、ポインターを合わせると全体が表示されます。',
        'zh-CN': '修复：Claude 与 Codex 分格的 token 统计改成逐段读取对话记录，读很长的记录时内存占用大幅降低；App 收到结束信号（SIGTERM）时会直接正常退出，不再卡在“确定要退出吗”，下次启动也不会被当成崩溃；账号跟随切换对话框里被截断的分格名称，悬停会显示全名。',
        'ko-KR': '수정: Claude와 Codex 패널의 토큰 통계가 대화 기록을 조금씩 읽도록 바뀌어 긴 기록에서도 메모리를 훨씬 적게 씁니다. 종료 신호(SIGTERM)를 받으면 앱이 종료 확인에서 멈추지 않고 정상 종료하므로 다음 실행 때 충돌로 취급되지 않습니다. 계정 따라 전환 대화 상자에서 잘린 패널 이름은 마우스를 올리면 전체가 표시됩니다.',
        'es-ES': 'Correcciones: las estadísticas de tokens de los paneles de Claude y Codex leen ahora la transcripción por partes y usan mucha menos memoria con transcripciones largas; la app se cierra con normalidad al recibir una señal de terminación (SIGTERM) en vez de quedarse en la confirmación de salida, así que el siguiente inicio ya no lo toma por un fallo; y un nombre de panel cortado en el cuadro de cambio de cuenta compartido se ve completo al pasar el puntero.',
        'fr-FR': 'Corrections : les statistiques de tokens des panneaux Claude et Codex lisent désormais la transcription morceau par morceau et utilisent bien moins de mémoire sur les longues transcriptions ; l’app se ferme normalement sur un signal d’arrêt (SIGTERM) au lieu de rester sur la confirmation de fermeture, si bien que le lancement suivant ne le prend plus pour un plantage ; et un nom de panneau tronqué dans la boîte de dialogue de changement de compte suivi s’affiche en entier au survol.',
        'de-DE': 'Korrekturen: Die Token-Statistik für Claude- und Codex-Bereiche liest das Transkript jetzt stückweise und braucht bei langen Transkripten viel weniger Speicher; die App beendet sich bei einem Beendigungssignal (SIGTERM) normal, statt bei der Beenden-Bestätigung stehen zu bleiben, sodass der nächste Start das nicht mehr als Absturz wertet; und ein abgeschnittener Bereichsname im Dialog für den gemeinsamen Kontowechsel erscheint beim Darüberfahren vollständig.',
        'pt-BR': 'Correções: as estatísticas de tokens dos painéis do Claude e do Codex agora leem a transcrição aos poucos e usam muito menos memória em transcrições longas; o app fecha normalmente ao receber um sinal de término (SIGTERM) em vez de parar na confirmação de saída, então a próxima abertura não trata isso mais como uma falha; e um nome de painel cortado na caixa de troca de conta acompanhada aparece inteiro ao passar o mouse.',
        'ru-RU': 'Исправления: статистика токенов для панелей Claude и Codex теперь читает журнал разговора по частям и тратит гораздо меньше памяти на длинных журналах; приложение по сигналу завершения (SIGTERM) закрывается обычным образом, а не останавливается на подтверждении выхода, поэтому следующий запуск больше не считает это сбоем; а обрезанное имя панели в диалоге совместного переключения аккаунта при наведении показывается полностью.',
        'vi-VN': 'Sửa lỗi: thống kê token của khung Claude và Codex giờ đọc bản ghi hội thoại từng phần, dùng ít bộ nhớ hơn nhiều với bản ghi dài; ứng dụng thoát bình thường khi nhận tín hiệu kết thúc (SIGTERM) thay vì dừng ở hộp xác nhận thoát, nên lần khởi động sau không còn coi đó là sự cố; và tên khung bị cắt trong hộp thoại chuyển tài khoản theo sẽ hiện đầy đủ khi di chuột lên.',
      },
    ],
  },
  {
    version: '0.2.43',
    title: {
      'zh-TW': 'Navide 工具連線更穩、開發者免重複登入，以及 Guard 加強',
      'en-US': 'Steadier Navide Tool Connections, One Sign-In for Developers and a Stronger Guard',
      'ja-JP': 'Navide ツールの接続が安定、開発者のサインインは一度だけ、Guard を強化',
      'zh-CN': 'Navide 工具连接更稳、开发者免重复登录，以及 Guard 加强',
      'ko-KR': '더 안정적인 Navide 도구 연결, 개발자 로그인 한 번으로, 더 강해진 Guard',
      'es-ES': 'Conexión más estable a las herramientas de Navide, un solo inicio de sesión para desarrolladores y un Guard más sólido',
      'fr-FR': 'Connexion plus stable aux outils Navide, une seule connexion pour les développeurs et un Guard renforcé',
      'de-DE': 'Stabilere Verbindung zu den Navide-Tools, eine Anmeldung für Entwickler und ein stärkerer Guard',
      'pt-BR': 'Conexão mais estável com as ferramentas do Navide, um só login para desenvolvedores e um Guard mais forte',
      'ru-RU': 'Стабильнее подключение к инструментам Navide, один вход для разработчиков и усиленный Guard',
      'vi-VN': 'Kết nối công cụ Navide ổn định hơn, nhà phát triển chỉ đăng nhập một lần và Guard mạnh hơn',
    },
    highlights: [
      {
        'zh-TW': 'Navide 工具連線：一次重開很多分格時，Navide 會分批啟動（一次最多 4 個），Claude 分格的連線等待也從 30 秒放寬到 120 秒，降低分格連不上、要手動打 /mcp 的機會。如果某個分格 3 分鐘後還沒連上，標題列會出現徽章並跳出通知（已綁定的 Telegram 對話也會收到），按「重連」就會在同一段對話上重建分格（還沒對話過的分格會重新開一個）；分格忙碌時不會重建，也不會自動重建。',
        'en-US': 'Navide tools: when many panes reopen at once, Navide starts them in batches (at most 4 at a time), and Claude panes get 120 seconds instead of 30 to connect, making it less likely that a pane is left without Navide tools until you run /mcp. A pane still not connected after 3 minutes gets a title-bar badge and a notification (bound Telegram chats are told too); Reconnect rebuilds it on the same conversation (a pane with no conversation yet reopens fresh). A busy pane is not rebuilt, and nothing is rebuilt automatically.',
        'ja-JP': 'Navide ツール：多数のペインを一度に開き直すとき、Navide は分割して起動し（同時に最大 4 つ）、Claude ペインの接続待ちも 30 秒から 120 秒に延びたため、/mcp を手で実行するまで Navide ツールがつながらないペインが起きにくくなりました。3 分たってもつながらないペインにはタイトルバーにバッジと通知が出て（連携中の Telegram チャットにも届きます）、「再接続」で同じ会話のままペインを作り直せます（まだ会話していないペインは新しく開き直します）。作業中のペインは作り直さず、自動で作り直すこともありません。',
        'zh-CN': 'Navide 工具连接：一次重开很多分格时，Navide 会分批启动（一次最多 4 个），Claude 分格的连接等待也从 30 秒放宽到 120 秒，降低分格连不上、要手动输入 /mcp 的机会。如果某个分格 3 分钟后还没连上，标题栏会出现徽章并弹出通知（已绑定的 Telegram 对话也会收到），点“重连”就会在同一段对话上重建分格（还没对话过的分格会重新开一个）；分格忙碌时不会重建，也不会自动重建。',
        'ko-KR': 'Navide 도구: 여러 패널을 한꺼번에 다시 열 때 Navide가 나눠서 시작하고(한 번에 최대 4개), Claude 패널의 연결 대기 시간도 30초에서 120초로 늘어 /mcp를 직접 실행할 때까지 Navide 도구 없이 남는 패널이 생길 가능성이 줄었습니다. 3분이 지나도 연결되지 않은 패널에는 제목 표시줄 배지와 알림이 표시되며(연결된 Telegram 대화에도 알림), "다시 연결"을 누르면 같은 대화로 패널을 다시 만듭니다(아직 대화가 없는 패널은 새로 엽니다). 작업 중인 패널은 다시 만들지 않으며, 자동으로 다시 만들지도 않습니다.',
        'es-ES': 'Herramientas de Navide: al reabrir muchos paneles a la vez, Navide los inicia por tandas (como máximo 4 a la vez) y los paneles de Claude tienen 120 segundos en vez de 30 para conectarse, así que es menos probable que un panel se quede sin las herramientas de Navide hasta que ejecutes /mcp. Un panel que sigue sin conectarse a los 3 minutos muestra una insignia en la barra de título y una notificación (también se avisa a los chats de Telegram vinculados); Reconectar lo reconstruye en la misma conversación (un panel que aún no tiene conversación se abre de nuevo). Un panel ocupado no se reconstruye, y nada se reconstruye automáticamente.',
        'fr-FR': 'Outils Navide : quand de nombreux panneaux se rouvrent en même temps, Navide les démarre par lots (4 au plus à la fois) et les panneaux Claude ont 120 secondes au lieu de 30 pour se connecter : il est moins probable qu’un panneau reste sans les outils Navide jusqu’à ce que vous lanciez /mcp. Un panneau toujours pas connecté au bout de 3 minutes affiche un badge dans sa barre de titre et une notification (les discussions Telegram liées sont aussi prévenues) ; Reconnecter le reconstruit sur la même conversation (un panneau sans conversation est rouvert à neuf). Un panneau occupé n’est pas reconstruit, et rien n’est reconstruit automatiquement.',
        'de-DE': 'Navide-Tools: Öffnen sich viele Bereiche gleichzeitig, startet Navide sie in Gruppen (höchstens 4 auf einmal), und Claude-Bereiche haben 120 statt 30 Sekunden zum Verbinden. So bleibt ein Bereich seltener ohne Navide-Tools, bis Sie /mcp ausführen. Ist ein Bereich nach 3 Minuten noch nicht verbunden, zeigt er ein Abzeichen in der Titelleiste und eine Benachrichtigung (verknüpfte Telegram-Chats erfahren es auch); Neu verbinden baut ihn in derselben Unterhaltung neu auf (ein Bereich ohne bisherige Unterhaltung wird neu geöffnet). Ein beschäftigter Bereich wird nicht neu aufgebaut, und nichts wird automatisch neu aufgebaut.',
        'pt-BR': 'Ferramentas do Navide: quando muitos painéis reabrem ao mesmo tempo, o Navide os inicia em lotes (no máximo 4 por vez), e os painéis do Claude têm 120 segundos em vez de 30 para conectar, o que torna menos provável um painel ficar sem as ferramentas do Navide até você rodar /mcp. Um painel ainda sem conexão após 3 minutos mostra um selo na barra de título e uma notificação (os chats do Telegram vinculados também são avisados); Reconectar o reconstrói na mesma conversa (um painel ainda sem conversa é aberto do zero). Um painel ocupado não é reconstruído, e nada é reconstruído automaticamente.',
        'ru-RU': 'Инструменты Navide: когда много панелей открываются заново одновременно, Navide запускает их партиями (не больше 4 сразу), а панелям Claude на подключение даётся 120 секунд вместо 30, так что панели реже остаются без инструментов Navide до ручного /mcp. Если панель не подключилась и через 3 минуты, в её заголовке появляется значок и уведомление (привязанные чаты Telegram тоже получают сообщение); «Переподключить» пересоздаёт панель в том же разговоре (панель, в которой ещё не было разговора, открывается заново). Занятая панель не пересоздаётся, и ничего не пересоздаётся автоматически.',
        'vi-VN': 'Công cụ Navide: khi mở lại nhiều khung cùng lúc, Navide khởi động theo từng đợt (tối đa 4 khung mỗi lần) và khung Claude có 120 giây thay vì 30 giây để kết nối, nên ít có khả năng một khung bị thiếu công cụ Navide cho đến khi bạn chạy /mcp. Khung vẫn chưa kết nối sau 3 phút sẽ có huy hiệu trên thanh tiêu đề và thông báo (các cuộc trò chuyện Telegram đã liên kết cũng được báo); Kết nối lại sẽ dựng lại khung trên cùng cuộc trò chuyện (khung chưa có cuộc trò chuyện nào sẽ được mở mới). Khung đang bận sẽ không bị dựng lại, và không có gì được dựng lại tự động.',
      },
      {
        'zh-TW': '分格之間傳訊息：訊息送到還沒打開的分格時，會明確回報「還沒送達、正在等待」；等超過 10 分鐘，持有那個分格的視窗會提醒你，並讓你決定要不要打開它。分格不會自己打開。',
        'en-US': 'Messages between panes: a message sent to a pane that has not been opened yet now says plainly that it is waiting, not delivered. After 10 minutes the window holding that pane reminds you and offers to open it; the pane never opens by itself.',
        'ja-JP': 'ペイン間のメッセージ：まだ開いていないペインに送ったメッセージは、「未配信で待機中」とはっきり返すようになりました。10 分たつと、そのペインを持つウィンドウが知らせて、開くかどうかを選べます。ペインが勝手に開くことはありません。',
        'zh-CN': '分格之间传消息：消息发到还没打开的分格时，会明确回报“还没送达、正在等待”；等超过 10 分钟，持有那个分格的窗口会提醒你，并让你决定要不要打开它。分格不会自己打开。',
        'ko-KR': '패널 간 메시지: 아직 열지 않은 패널로 보낸 메시지는 이제 "전달되지 않고 대기 중"이라고 분명히 알려 줍니다. 10분이 지나면 그 패널이 있는 창이 알려 주고 열지 묻습니다. 패널이 저절로 열리지는 않습니다.',
        'es-ES': 'Mensajes entre paneles: un mensaje enviado a un panel que aún no se ha abierto indica claramente que está esperando y no se ha entregado. A los 10 minutos, la ventana que tiene ese panel te avisa y ofrece abrirlo; el panel nunca se abre solo.',
        'fr-FR': 'Messages entre panneaux : un message envoyé à un panneau pas encore ouvert indique clairement qu’il attend et n’a pas été remis. Au bout de 10 minutes, la fenêtre qui contient ce panneau vous prévient et propose de l’ouvrir ; le panneau ne s’ouvre jamais tout seul.',
        'de-DE': 'Nachrichten zwischen Bereichen: Eine Nachricht an einen Bereich, der noch nicht geöffnet ist, sagt jetzt klar, dass sie wartet und nicht zugestellt ist. Nach 10 Minuten erinnert Sie das Fenster mit diesem Bereich und bietet an, ihn zu öffnen; der Bereich öffnet sich nie von selbst.',
        'pt-BR': 'Mensagens entre painéis: uma mensagem enviada a um painel que ainda não foi aberto agora diz claramente que está aguardando, não entregue. Após 10 minutos, a janela que contém esse painel avisa você e oferece abri-lo; o painel nunca abre sozinho.',
        'ru-RU': 'Сообщения между панелями: сообщение, отправленное в ещё не открытую панель, теперь прямо сообщает, что оно ждёт и не доставлено. Через 10 минут окно с этой панелью напомнит об этом и предложит её открыть; сама панель не открывается.',
        'vi-VN': 'Tin nhắn giữa các khung: tin nhắn gửi tới khung chưa được mở giờ báo rõ là đang chờ, chưa được giao. Sau 10 phút, cửa sổ chứa khung đó sẽ nhắc bạn và đề nghị mở nó; khung không bao giờ tự mở.',
      },
      {
        'zh-TW': 'Marketplace 開發者：已登入 Navide Cloud 時，開發者頁會直接沿用同一個帳號，不用再開瀏覽器登入一次；要取得發佈權限前，Navide 會先跳出自己的確認視窗請你同意。伺服器端尚未開通這項功能，目前仍用瀏覽器登入。',
        'en-US': 'Marketplace developers: signed in to Navide Cloud, the Developer page reuses that account instead of asking you to sign in again in the browser, and Navide asks in its own confirmation dialog before it takes publishing rights. The server side is not switched on yet, so for now you still sign in through the browser.',
        'ja-JP': 'Marketplace の開発者：Navide Cloud にサインインしていれば、開発者ページは同じアカウントをそのまま使い、ブラウザーでもう一度サインインする必要はありません。公開の権限を得る前には、Navide 自身の確認ダイアログで同意を求めます。サーバー側ではまだ有効になっていないため、現在は引き続きブラウザーでサインインします。',
        'zh-CN': 'Marketplace 开发者：已登录 Navide Cloud 时，开发者页面会直接沿用同一个账号，不用再打开浏览器登录一次；要取得发布权限前，Navide 会先弹出自己的确认窗口请你同意。服务器端尚未开通这项功能，目前仍用浏览器登录。',
        'ko-KR': 'Marketplace 개발자: Navide Cloud에 로그인되어 있으면 개발자 페이지가 같은 계정을 그대로 사용하므로 브라우저에서 다시 로그인할 필요가 없고, 게시 권한을 받기 전에는 Navide 자체 확인 창에서 동의를 묻습니다. 서버 쪽에서 아직 이 기능이 열리지 않아, 지금은 계속 브라우저로 로그인합니다.',
        'es-ES': 'Desarrolladores de Marketplace: con la sesión de Navide Cloud iniciada, la página de Desarrollador usa esa misma cuenta en lugar de pedirte que inicies sesión otra vez en el navegador, y Navide te pide confirmación en su propio cuadro de diálogo antes de obtener permisos de publicación. El servidor aún no tiene esta función activada, así que por ahora sigues iniciando sesión en el navegador.',
        'fr-FR': 'Développeurs Marketplace : connecté à Navide Cloud, la page Développeur reprend ce compte au lieu de vous demander de vous reconnecter dans le navigateur, et Navide vous demande confirmation dans sa propre boîte de dialogue avant d’obtenir les droits de publication. Le côté serveur n’est pas encore activé : pour l’instant, la connexion se fait toujours dans le navigateur.',
        'de-DE': 'Marketplace-Entwickler: Sind Sie bei Navide Cloud angemeldet, verwendet die Entwicklerseite dieses Konto, statt Sie erneut im Browser anmelden zu lassen, und Navide fragt in einem eigenen Bestätigungsdialog, bevor es Veröffentlichungsrechte erhält. Serverseitig ist das noch nicht freigeschaltet, deshalb melden Sie sich vorerst weiterhin im Browser an.',
        'pt-BR': 'Desenvolvedores do Marketplace: com login no Navide Cloud, a página de Desenvolvedor usa essa mesma conta em vez de pedir um novo login no navegador, e o Navide pede confirmação na própria caixa de diálogo antes de obter permissão de publicação. O lado do servidor ainda não foi ativado, então por enquanto o login continua pelo navegador.',
        'ru-RU': 'Разработчики Marketplace: если вы вошли в Navide Cloud, страница разработчика использует этот же аккаунт и не просит снова входить в браузере, а перед получением прав на публикацию Navide спрашивает подтверждение в собственном диалоге. На стороне сервера это ещё не включено, поэтому пока вход по-прежнему выполняется через браузер.',
        'vi-VN': 'Nhà phát triển Marketplace: khi đã đăng nhập Navide Cloud, trang Nhà phát triển dùng luôn tài khoản đó thay vì bắt bạn đăng nhập lại trên trình duyệt, và Navide hỏi bạn trong hộp thoại xác nhận của chính nó trước khi nhận quyền phát hành. Phía máy chủ chưa bật tính năng này, nên hiện tại bạn vẫn đăng nhập qua trình duyệt.',
      },
      {
        'zh-TW': 'Navide Guard：用超長、Guard 追不到內容的變數來讀檔或上傳時，會先停下來問你（新規則「讀取或上傳的路徑存在過長、Guard 無法追蹤的變數裡」）；Windows 與 PowerShell 路徑裡的反斜線填充（例如 \\.\\.\\）會先收合再判讀；PowerShell 用 curl.exe 或 Invoke-WebRequest 從標準輸入上傳憑證，會標成「上傳憑證」。',
        'en-US': 'Navide Guard: reading or uploading a file through a variable too long for Guard to follow now asks first (the new rule dynamic-path-read); backslash padding in Windows and PowerShell paths (such as \\.\\.\\) is folded before matching; and in PowerShell, sending credentials from standard input with curl.exe or Invoke-WebRequest is marked as a credential upload.',
        'ja-JP': 'Navide Guard：Guard が中身を追えないほど長い変数でファイルを読んだりアップロードしたりすると、先に確認を求めます（新しいルール dynamic-path-read）。Windows と PowerShell のパスに入ったバックスラッシュの水増し（\\.\\.\\ など）はまとめてから判定し、PowerShell で curl.exe や Invoke-WebRequest を使って標準入力から認証情報を送ると「認証情報の送信」として扱います。',
        'zh-CN': 'Navide Guard：用超长、Guard 追不到内容的变量来读文件或上传时，会先停下来问你（新规则“读取或上传的路径存放在过长、Guard 无法追踪的变量中”）；Windows 与 PowerShell 路径里的反斜杠填充（例如 \\.\\.\\）会先合并再判断；PowerShell 用 curl.exe 或 Invoke-WebRequest 从标准输入上传凭据，会标为“上传凭据”。',
        'ko-KR': 'Navide Guard: Guard가 내용을 따라갈 수 없을 만큼 긴 변수로 파일을 읽거나 업로드하면 먼저 묻습니다(새 규칙 dynamic-path-read). Windows와 PowerShell 경로의 백슬래시 채우기(예: \\.\\.\\)는 정리한 뒤 판정하고, PowerShell에서 curl.exe나 Invoke-WebRequest로 표준 입력의 자격 증명을 보내면 자격 증명 업로드로 표시합니다.',
        'es-ES': 'Navide Guard: leer o subir un archivo mediante una variable demasiado larga para que Guard la siga ahora pregunta primero (la nueva regla dynamic-path-read); el relleno con barras invertidas en rutas de Windows y PowerShell (como \\.\\.\\) se simplifica antes de comprobarlo; y en PowerShell, enviar credenciales desde la entrada estándar con curl.exe o Invoke-WebRequest se marca como subida de credenciales.',
        'fr-FR': 'Navide Guard : lire ou envoyer un fichier via une variable trop longue pour que Guard la suive demande désormais d’abord (nouvelle règle dynamic-path-read) ; le remplissage par barres obliques inverses dans les chemins Windows et PowerShell (comme \\.\\.\\) est replié avant l’analyse ; et dans PowerShell, envoyer des identifiants depuis l’entrée standard avec curl.exe ou Invoke-WebRequest est signalé comme un envoi d’identifiants.',
        'de-DE': 'Navide Guard: Eine Datei über eine Variable zu lesen oder hochzuladen, die zu lang ist, als dass Guard ihr folgen kann, fragt jetzt zuerst (neue Regel dynamic-path-read); Backslash-Auffüllung in Windows- und PowerShell-Pfaden (etwa \\.\\.\\) wird vor der Prüfung zusammengefasst; und in PowerShell wird das Senden von Zugangsdaten über die Standardeingabe mit curl.exe oder Invoke-WebRequest als Hochladen von Zugangsdaten markiert.',
        'pt-BR': 'Navide Guard: ler ou enviar um arquivo por meio de uma variável longa demais para o Guard acompanhar agora pergunta antes (a nova regra dynamic-path-read); o preenchimento com barras invertidas em caminhos do Windows e do PowerShell (como \\.\\.\\) é simplificado antes da verificação; e no PowerShell, enviar credenciais pela entrada padrão com curl.exe ou Invoke-WebRequest é marcado como envio de credenciais.',
        'ru-RU': 'Navide Guard: чтение или отправка файла через переменную, слишком длинную, чтобы Guard мог её отследить, теперь сначала требует подтверждения (новое правило dynamic-path-read); заполнение путей обратными косыми чертами в Windows и PowerShell (например, \\.\\.\\) сворачивается перед проверкой; а отправка учётных данных из стандартного ввода через curl.exe или Invoke-WebRequest в PowerShell отмечается как выгрузка учётных данных.',
        'vi-VN': 'Navide Guard: đọc hoặc tải tệp lên qua một biến quá dài để Guard theo dõi giờ sẽ hỏi trước (quy tắc mới dynamic-path-read); phần đệm dấu gạch chéo ngược trong đường dẫn Windows và PowerShell (như \\.\\.\\) được thu gọn trước khi kiểm tra; và trong PowerShell, gửi thông tin xác thực từ đầu vào chuẩn bằng curl.exe hoặc Invoke-WebRequest được đánh dấu là tải thông tin xác thực lên.',
      },
      {
        'zh-TW': '修正：重開工作區不再多出一個空的「Default 0/0」分頁；新增、改名或刪除帳號後馬上關掉視窗，其他視窗的帳號清單與額度徽章也會更新；工作區資料夾很深（常見於中文路徑）時，Grok 分格也接得回對話。',
        'en-US': 'Fixes: reopening a workspace no longer adds an empty "Default 0/0" tab; adding, renaming or removing an account and closing the window right away now updates other windows\' account lists and quota badges; and Grok panes in deeply nested workspace folders (common with CJK paths) resume their conversations.',
        'ja-JP': '修正：ワークスペースを開き直しても、空の「Default 0/0」タブが増えなくなりました。アカウントを追加・名前変更・削除してすぐウィンドウを閉じても、ほかのウィンドウのアカウント一覧と利用枠バッジが更新されます。ワークスペースのフォルダーが深い場合（日本語や中国語のパスでよくあります）も、Grok ペインが会話を再開できます。',
        'zh-CN': '修复：重开工作区不再多出一个空的“Default 0/0”标签页；新增、改名或删除账号后马上关掉窗口，其他窗口的账号列表与额度徽章也会更新；工作区文件夹很深（常见于中文路径）时，Grok 分格也接得回对话。',
        'ko-KR': '수정: 작업 공간을 다시 열어도 빈 "Default 0/0" 탭이 더 생기지 않습니다. 계정을 추가·이름 변경·삭제한 뒤 바로 창을 닫아도 다른 창의 계정 목록과 사용량 배지가 갱신됩니다. 작업 공간 폴더가 깊은 경우(한중일 문자 경로에서 흔함)에도 Grok 패널이 대화를 이어갑니다.',
        'es-ES': 'Correcciones: reabrir un espacio de trabajo ya no añade una pestaña vacía «Default 0/0»; añadir, renombrar o quitar una cuenta y cerrar la ventana enseguida ahora actualiza las listas de cuentas y las insignias de cuota de las demás ventanas; y los paneles de Grok en carpetas de espacio de trabajo muy anidadas (habitual con rutas en chino, japonés o coreano) reanudan sus conversaciones.',
        'fr-FR': 'Corrections : rouvrir un espace de travail n’ajoute plus d’onglet vide « Default 0/0 » ; ajouter, renommer ou supprimer un compte puis fermer aussitôt la fenêtre met désormais à jour les listes de comptes et les badges de quota des autres fenêtres ; et les panneaux Grok dans des dossiers d’espace de travail très imbriqués (fréquent avec des chemins en chinois, japonais ou coréen) reprennent leurs conversations.',
        'de-DE': 'Korrekturen: Beim erneuten Öffnen eines Arbeitsbereichs erscheint kein leerer Tab „Default 0/0“ mehr; wer ein Konto hinzufügt, umbenennt oder entfernt und das Fenster sofort schließt, sieht die Kontolisten und Kontingentabzeichen der anderen Fenster jetzt aktualisiert; und Grok-Bereiche in tief verschachtelten Arbeitsbereichsordnern (häufig bei chinesischen, japanischen oder koreanischen Pfaden) setzen ihre Unterhaltungen fort.',
        'pt-BR': 'Correções: reabrir um espaço de trabalho não adiciona mais uma aba vazia "Default 0/0"; adicionar, renomear ou remover uma conta e fechar a janela logo em seguida agora atualiza as listas de contas e os selos de cota das outras janelas; e painéis do Grok em pastas de espaço de trabalho muito aninhadas (comum com caminhos em chinês, japonês ou coreano) retomam suas conversas.',
        'ru-RU': 'Исправления: при повторном открытии рабочей области больше не появляется пустая вкладка «Default 0/0»; если добавить, переименовать или удалить аккаунт и сразу закрыть окно, списки аккаунтов и значки лимитов в других окнах теперь обновляются; панели Grok в глубоко вложенных папках рабочей области (часто с путями на китайском, японском или корейском) снова продолжают разговоры.',
        'vi-VN': 'Sửa lỗi: mở lại một không gian làm việc không còn thêm thẻ trống "Default 0/0"; thêm, đổi tên hoặc xóa tài khoản rồi đóng cửa sổ ngay giờ vẫn cập nhật danh sách tài khoản và huy hiệu hạn mức ở các cửa sổ khác; và khung Grok trong thư mục không gian làm việc lồng sâu (thường gặp với đường dẫn tiếng Trung, Nhật, Hàn) tiếp tục được cuộc trò chuyện.',
      },
      {
        'zh-TW': '安全性：後端的 opentelemetry-api 升到 1.45.2，修正 CVE-2026-126360（特製的 traceparent 值會讓解析耗用大量 CPU）。Navide 不會走到這段程式，這次是預防性更新；另外有 8 個相依套件小版本更新。',
        'en-US': 'Security: the backend\'s opentelemetry-api is now 1.45.2, which fixes CVE-2026-126360 (a crafted traceparent value could make parsing use a lot of CPU). Navide does not reach that code, so this is a precautionary update. Eight other dependencies got minor updates.',
        'ja-JP': 'セキュリティ：バックエンドの opentelemetry-api を 1.45.2 に更新し、CVE-2026-126360（細工した traceparent 値で解析が CPU を大量に消費する問題）を修正しました。Navide はこのコードを通らないため予防的な更新です。ほかに 8 つの依存パッケージを小さく更新しました。',
        'zh-CN': '安全：后端的 opentelemetry-api 升到 1.45.2，修复 CVE-2026-126360（特制的 traceparent 值会让解析占用大量 CPU）。Navide 不会走到这段代码，这次是预防性更新；另外有 8 个依赖包小版本更新。',
        'ko-KR': '보안: 백엔드의 opentelemetry-api를 1.45.2로 올려 CVE-2026-126360(조작된 traceparent 값이 파싱에 CPU를 과도하게 쓰게 하는 문제)을 수정했습니다. Navide는 이 코드를 거치지 않으므로 예방 차원의 업데이트입니다. 다른 의존성 패키지 8개도 소규모 업데이트되었습니다.',
        'es-ES': 'Seguridad: el opentelemetry-api del backend pasa a la 1.45.2, que corrige CVE-2026-126360 (un valor traceparent manipulado podía hacer que el análisis consumiera mucha CPU). Navide no llega a ese código, así que es una actualización preventiva. Otras ocho dependencias recibieron actualizaciones menores.',
        'fr-FR': 'Sécurité : l’opentelemetry-api du backend passe en 1.45.2, qui corrige CVE-2026-126360 (une valeur traceparent forgée pouvait faire consommer beaucoup de CPU à l’analyse). Navide n’atteint pas ce code : c’est une mise à jour préventive. Huit autres dépendances ont reçu des mises à jour mineures.',
        'de-DE': 'Sicherheit: opentelemetry-api im Backend ist jetzt 1.45.2 und behebt CVE-2026-126360 (ein präparierter traceparent-Wert konnte beim Parsen viel CPU verbrauchen). Navide erreicht diesen Code nicht, es ist also ein vorsorgliches Update. Acht weitere Abhängigkeiten erhielten kleinere Updates.',
        'pt-BR': 'Segurança: o opentelemetry-api do backend agora é 1.45.2, que corrige a CVE-2026-126360 (um valor traceparent forjado podia fazer a análise consumir muita CPU). O Navide não chega a esse código, então é uma atualização preventiva. Outras oito dependências receberam atualizações menores.',
        'ru-RU': 'Безопасность: opentelemetry-api в бэкенде обновлён до 1.45.2, где исправлена CVE-2026-126360 (специально составленное значение traceparent могло заставить разбор тратить много CPU). Navide не доходит до этого кода, поэтому обновление профилактическое. Ещё восемь зависимостей получили минорные обновления.',
        'vi-VN': 'Bảo mật: opentelemetry-api của backend được nâng lên 1.45.2, sửa CVE-2026-126360 (một giá trị traceparent được tạo đặc biệt có thể khiến việc phân tích tốn nhiều CPU). Navide không đi tới đoạn mã này nên đây là bản cập nhật phòng ngừa. Tám gói phụ thuộc khác cũng được cập nhật nhỏ.',
      },
    ],
  },
  {
    version: '0.2.42',
    title: {
      'zh-TW': '在 Telegram 切換模型、看得懂的額度條，以及重新打開關閉的視窗',
      'en-US': 'Switch Models from Telegram, Clearer Quota Bars and Reopen Closed Windows',
      'ja-JP': 'Telegram からモデル切り替え、わかりやすい利用枠バー、閉じたウィンドウの再表示',
      'zh-CN': '在 Telegram 切换模型、看得懂的额度条，以及重新打开关闭的窗口',
      'ko-KR': 'Telegram에서 모델 전환, 알아보기 쉬운 사용량 막대, 닫은 창 다시 열기',
      'es-ES': 'Cambia de modelo desde Telegram, barras de cuota más claras y reabre ventanas cerradas',
      'fr-FR': 'Changer de modèle depuis Telegram, des barres de quota plus claires et la réouverture des fenêtres fermées',
      'de-DE': 'Modellwechsel über Telegram, klarere Kontingentbalken und geschlossene Fenster wieder öffnen',
      'pt-BR': 'Troque de modelo pelo Telegram, barras de cota mais claras e reabra janelas fechadas',
      'ru-RU': 'Смена модели из Telegram, понятные полосы лимитов и повторное открытие закрытых окон',
      'vi-VN': 'Đổi mô hình từ Telegram, thanh hạn mức dễ hiểu hơn và mở lại cửa sổ đã đóng',
    },
    highlights: [
      {
        'zh-TW': '切換模型：在 Telegram 用 `/model` 或 `/status` 下方的按鈕切換分格的模型，先選分格、再選模型。只改這次對話；分格忙碌時，會等它閒下來再換。在較高的 Linux 視窗裡，`cli_set_model` 現在會直接切換 Claude，不再重開分格；模型選單開著的時候，訊息會先等一下，不會打進選單。',
        'en-US': 'Model switching: switch a pane’s model from Telegram with `/model` or the button under `/status`: pick the pane, then the model. Only this conversation changes, and a busy pane switches once it is idle. In a tall Linux window `cli_set_model` now switches Claude in place instead of restarting the pane, and messages wait while the model picker is open.',
        'ja-JP': 'モデル切り替え：Telegram で `/model` または `/status` の下のボタンから、ペインのモデルを切り替えられます。ペインを選び、次にモデルを選びます。変わるのはこの会話だけで、作業中のペインはアイドルになってから切り替わります。縦に長い Linux のウィンドウでも、`cli_set_model` は Claude をその場で切り替え、ペインを再起動しなくなりました。モデル選択メニューが開いている間、メッセージは待機し、メニューに入力されません。',
        'zh-CN': '切换模型：在 Telegram 用 `/model` 或 `/status` 下方的按钮切换分格的模型，先选分格、再选模型。只改这次对话；分格忙碌时，会等它空闲下来再换。在较高的 Linux 窗口里，`cli_set_model` 现在会直接切换 Claude，不再重开分格；模型菜单打开时，消息会先等一下，不会打进菜单。',
        'ko-KR': '모델 전환: Telegram에서 `/model` 또는 `/status` 아래 버튼으로 패널의 모델을 바꿀 수 있습니다. 패널을 고른 다음 모델을 고릅니다. 이번 대화만 바뀌며, 작업 중인 패널은 유휴 상태가 되면 바뀝니다. 세로로 긴 Linux 창에서도 이제 `cli_set_model`이 패널을 다시 시작하지 않고 Claude를 그 자리에서 전환하며, 모델 선택기가 열려 있는 동안 메시지는 기다렸다가 전달되어 선택기에 입력되지 않습니다.',
        'es-ES': 'Cambio de modelo: cambia el modelo de un panel desde Telegram con `/model` o con el botón bajo `/status`: elige el panel y luego el modelo. Solo cambia esta conversación, y un panel ocupado cambia cuando queda inactivo. En una ventana alta de Linux, `cli_set_model` ahora cambia Claude en el sitio en lugar de reiniciar el panel, y los mensajes esperan mientras el selector de modelos está abierto.',
        'fr-FR': 'Changement de modèle : changez le modèle d’un panneau depuis Telegram avec `/model` ou le bouton sous `/status` : choisissez le panneau, puis le modèle. Seule cette conversation change, et un panneau occupé change dès qu’il est inactif. Dans une fenêtre Linux haute, `cli_set_model` change désormais Claude sur place au lieu de redémarrer le panneau, et les messages attendent pendant que le sélecteur de modèle est ouvert.',
        'de-DE': 'Modellwechsel: Das Modell eines Bereichs lässt sich jetzt über Telegram mit `/model` oder der Schaltfläche unter `/status` wechseln: erst den Bereich wählen, dann das Modell. Nur dieses Gespräch ändert sich, und ein beschäftigter Bereich wechselt, sobald er untätig ist. In einem hohen Linux-Fenster wechselt `cli_set_model` Claude jetzt direkt, statt den Bereich neu zu starten, und Nachrichten warten, solange die Modellauswahl offen ist.',
        'pt-BR': 'Troca de modelo: troque o modelo de um painel pelo Telegram com `/model` ou o botão abaixo de `/status`: escolha o painel e depois o modelo. Só esta conversa muda, e um painel ocupado troca quando fica ocioso. Numa janela alta do Linux, `cli_set_model` agora troca o Claude no lugar, sem reiniciar o painel, e as mensagens esperam enquanto o seletor de modelo está aberto.',
        'ru-RU': 'Смена модели: модель панели можно сменить из Telegram командой `/model` или кнопкой под `/status`: сначала выберите панель, затем модель. Меняется только этот разговор, а занятая панель переключится, когда освободится. В высоком окне Linux `cli_set_model` теперь переключает Claude на месте, не перезапуская панель, а сообщения ждут, пока открыт выбор модели.',
        'vi-VN': 'Đổi mô hình: đổi mô hình của một khung từ Telegram bằng `/model` hoặc nút bên dưới `/status`: chọn khung, rồi chọn mô hình. Chỉ cuộc trò chuyện này thay đổi, và khung đang bận sẽ đổi khi rảnh. Trong cửa sổ Linux cao, `cli_set_model` giờ đổi Claude ngay tại chỗ thay vì khởi động lại khung, và tin nhắn sẽ chờ trong lúc bộ chọn mô hình đang mở.',
      },
      {
        'zh-TW': '帳號：帳號卡上每條額度條都會標出名稱、還剩多少和何時重置（當地時間並附倒數）。資料過期時，卡片會提示並把數字變灰。已登入的第二個 Claude 帳號可以設成「新分格用這個帳號的資料夾」，不必切換 live 登入；切換後若新帳號登不進去，Navide 會提示你在任一分格 `/login` 一次，「登入過期」徽章也會在恢復後自動清掉。',
        'en-US': 'Accounts: each quota bar on an account card now says which one it is, how much is left and when it resets, in your local time with a countdown. When the reading is out of date, the card says so and greys the figures. A second signed-in Claude account can Open New Panes in Its Folder instead of switching the live login; after a switch Navide tells you if the new account needs `/login` once in any pane, and the login-expired badge clears itself once the pane is signed in again.',
        'ja-JP': 'アカウント：アカウントカードの利用枠バーごとに、名前、残り、リセット時刻（現地時刻とカウントダウン）が表示されます。データが古いときはカードがそう示し、数値をグレーにします。サインイン済みの 2 つ目の Claude アカウントは、ライブのログインを切り替えずに「新しいペインをこのアカウントのフォルダーで開く」に設定できます。切り替え後に新しいアカウントでサインインできないときは、どれか 1 つのペインで `/login` を 1 回実行するよう Navide が知らせ、ログイン期限切れのバッジもサインインし直すと自動で消えます。',
        'zh-CN': '账号：账号卡上每条额度条都会标出名称、还剩多少和何时重置（当地时间并附倒计时）。数据过期时，卡片会提示并把数字变灰。已登录的第二个 Claude 账号可以设为“新分格用这个账号的文件夹”，不必切换 live 登录；切换后如果新账号登录不了，Navide 会提示你在任一分格 `/login` 一次，“登录过期”徽章也会在恢复后自动清除。',
        'ko-KR': '계정: 계정 카드의 사용량 막대마다 이름, 남은 양, 초기화 시각(현지 시간과 카운트다운)이 표시됩니다. 데이터가 오래되면 카드가 이를 알리고 숫자를 회색으로 표시합니다. 로그인된 두 번째 Claude 계정은 라이브 로그인을 바꾸지 않고 "새 창을 이 계정 폴더에서 열기"로 설정할 수 있습니다. 전환 후 새 계정으로 로그인할 수 없으면 Navide가 아무 패널에서나 `/login`을 한 번 실행하라고 알려 주며, 로그인 만료 배지는 다시 로그인되면 저절로 사라집니다.',
        'es-ES': 'Cuentas: cada barra de cuota de una tarjeta de cuenta indica cuál es, cuánto queda y cuándo se restablece, en tu hora local y con cuenta atrás. Si los datos están desactualizados, la tarjeta lo indica y atenúa las cifras. Una segunda cuenta de Claude con la sesión iniciada puede usar Abrir paneles nuevos en su carpeta en lugar de cambiar el inicio de sesión activo; tras un cambio, Navide avisa si la nueva cuenta necesita `/login` una vez en cualquier panel, y la insignia de sesión caducada se quita sola cuando el panel vuelve a tener sesión.',
        'fr-FR': 'Comptes : chaque barre de quota d’une carte de compte indique de quel quota il s’agit, ce qui reste et quand il se réinitialise, à l’heure locale avec un compte à rebours. Quand les données ne sont plus à jour, la carte le signale et grise les chiffres. Un deuxième compte Claude connecté peut utiliser Ouvrir les nouveaux panneaux dans son dossier au lieu de changer la connexion active ; après un changement, Navide signale si le nouveau compte demande un `/login` dans un panneau, et le badge de connexion expirée disparaît seul une fois le panneau reconnecté.',
        'de-DE': 'Konten: Jeder Kontingentbalken auf einer Kontokarte zeigt, welches Kontingent er ist, was noch übrig ist und wann es zurückgesetzt wird, in Ortszeit mit Countdown. Sind die Daten veraltet, weist die Karte darauf hin und graut die Zahlen aus. Ein zweites angemeldetes Claude-Konto kann Neue Bereiche in seinem Ordner öffnen, statt die aktive Anmeldung zu wechseln; nach einem Wechsel meldet Navide, wenn das neue Konto einmal `/login` in einem beliebigen Bereich braucht, und das Abzeichen für abgelaufene Anmeldung verschwindet von selbst, sobald der Bereich wieder angemeldet ist.',
        'pt-BR': 'Contas: cada barra de cota num cartão de conta mostra qual é, quanto resta e quando é renovada, no seu horário local e com contagem regressiva. Quando os dados estão desatualizados, o cartão avisa e deixa os números em cinza. Uma segunda conta do Claude com sessão iniciada pode usar Abrir novos painéis na pasta dela em vez de trocar o login ativo; depois de uma troca, o Navide avisa se a nova conta precisa de `/login` uma vez em qualquer painel, e o selo de login expirado some sozinho quando o painel volta a estar conectado.',
        'ru-RU': 'Аккаунты: у каждой полосы лимита на карточке аккаунта указано, что это за лимит, сколько осталось и когда он сбросится — по местному времени, с обратным отсчётом. Если данные устарели, карточка сообщает об этом и делает цифры серыми. Для второго аккаунта Claude, в который выполнен вход, можно выбрать «Открывать новые панели в его папке» вместо смены активного входа; после переключения Navide сообщит, если новому аккаунту нужен один `/login` в любой панели, а значок истёкшего входа исчезает сам, когда панель снова вошла в систему.',
        'vi-VN': 'Tài khoản: mỗi thanh hạn mức trên thẻ tài khoản ghi rõ đó là hạn mức nào, phần còn lại và thời điểm đặt lại, theo giờ địa phương kèm đếm ngược. Khi dữ liệu đã cũ, thẻ sẽ báo và làm mờ các con số. Tài khoản Claude thứ hai đã đăng nhập có thể dùng Mở khung mới trong thư mục của tài khoản này thay vì chuyển đăng nhập đang dùng; sau khi chuyển, Navide báo nếu tài khoản mới cần chạy `/login` một lần ở bất kỳ khung nào, và huy hiệu đăng nhập hết hạn tự tắt khi khung đã đăng nhập lại.',
      },
      {
        'zh-TW': '視窗：「視窗」→「重新打開剛關閉的視窗」（macOS 為 ⇧⌘T）可以把關掉的視窗連同裡面所有工作區一起開回來，歡迎畫面也會列出「最近關閉的視窗」。Navide 會保留最近 10 個，重新啟動後也還在。',
        'en-US': 'Windows: Window → Reopen Closed Window (⇧⌘T on macOS) brings back a closed window with all its workspaces, and the welcome screen lists Recently Closed Windows. Navide keeps the last 10, even after a relaunch.',
        'ja-JP': 'ウィンドウ：「ウィンドウ」→「閉じたウィンドウを開き直す」（macOS では ⇧⌘T）で、閉じたウィンドウを中のワークスペースごと開き直せます。ウェルカム画面にも「最近閉じたウィンドウ」が表示されます。直近 10 件を、再起動後も保持します。',
        'zh-CN': '窗口：“窗口”→“重新打开刚关闭的窗口”（macOS 为 ⇧⌘T）可以把关掉的窗口连同里面所有工作区一起打开，欢迎页面也会列出“最近关闭的窗口”。Navide 会保留最近 10 个，重新启动后也还在。',
        'ko-KR': '창: "창" → "닫은 창 다시 열기"(macOS에서는 ⇧⌘T)로 닫은 창을 그 안의 모든 작업 공간과 함께 다시 열 수 있고, 시작 화면에도 "최근에 닫은 창"이 표시됩니다. 최근 10개를 다시 실행한 뒤에도 보관합니다.',
        'es-ES': 'Ventanas: Ventana → Reabrir ventana cerrada (⇧⌘T en macOS) recupera una ventana cerrada con todos sus espacios de trabajo, y la pantalla de bienvenida muestra Ventanas cerradas recientemente. Navide guarda las 10 últimas, incluso tras reiniciar.',
        'fr-FR': 'Fenêtres : Fenêtre → Rouvrir la fenêtre fermée (⇧⌘T sous macOS) rouvre une fenêtre fermée avec tous ses espaces de travail, et l’écran d’accueil affiche Fenêtres récemment fermées. Navide garde les 10 dernières, même après un redémarrage.',
        'de-DE': 'Fenster: Fenster → Geschlossenes Fenster wieder öffnen (⇧⌘T unter macOS) holt ein geschlossenes Fenster mit allen seinen Arbeitsbereichen zurück, und der Startbildschirm listet Zuletzt geschlossene Fenster. Navide behält die letzten 10, auch nach einem Neustart.',
        'pt-BR': 'Janelas: Janela → Reabrir janela fechada (⇧⌘T no macOS) traz de volta uma janela fechada com todos os seus espaços de trabalho, e a tela de boas-vindas mostra Janelas fechadas recentemente. O Navide guarda as 10 últimas, mesmo depois de reiniciar.',
        'ru-RU': 'Окна: Окно → Открыть закрытое окно снова (⇧⌘T в macOS) возвращает закрытое окно со всеми его рабочими пространствами, а на экране приветствия есть список «Недавно закрытые окна». Navide хранит последние 10 даже после перезапуска.',
        'vi-VN': 'Cửa sổ: Cửa sổ → Mở lại cửa sổ vừa đóng (⇧⌘T trên macOS) mở lại cửa sổ đã đóng cùng mọi không gian làm việc trong đó, và màn hình chào mừng có danh sách Cửa sổ đã đóng gần đây. Navide giữ 10 cửa sổ gần nhất, kể cả sau khi khởi động lại.',
      },
      {
        'zh-TW': '模型擂台（Beta，預設關閉）：到「設定 → 一般 → 實驗功能」打開，再用「發起模型擂台」把同一個任務交給 2 到 4 個模型，各自在自己的 worktree 裡做。並排比較它們的改動，再合併其中一個，或從幾個裡挑檔案組合。每個模型會同時用掉各自的額度。',
        'en-US': 'Model Arena (Beta, off by default): turn it on in Settings → General → Experimental features, then Start Model Arena gives one task to 2 to 4 models, each in its own worktree. Compare their changes side by side, then merge one, or mix files from several. Every model uses its own quota at the same time.',
        'ja-JP': 'モデルアリーナ（Beta、既定でオフ）：「設定 → 一般 → 実験的な機能」でオンにし、「モデルアリーナを開始」で同じタスクを 2〜4 個のモデルに渡します。各モデルはそれぞれの worktree で作業します。変更を並べて比べ、1 つをマージするか、複数からファイルを選んで組み合わせます。各モデルはそれぞれの利用枠を同時に使います。',
        'zh-CN': '模型擂台（Beta，默认关闭）：到“设置 → 一般 → 实验功能”打开，再用“发起模型擂台”把同一个任务交给 2 到 4 个模型，各自在自己的 worktree 里做。并排比较它们的改动，再合并其中一个，或从几个里挑文件组合。每个模型会同时用掉各自的额度。',
        'ko-KR': '모델 아레나(Beta, 기본값 꺼짐): "설정 → 일반 → 실험 기능"에서 켜고 "모델 아레나 시작"으로 같은 작업을 2~4개 모델에 맡깁니다. 각 모델은 자기 worktree에서 작업합니다. 변경 사항을 나란히 비교한 뒤 하나를 병합하거나 여러 결과에서 파일을 골라 합칠 수 있습니다. 각 모델은 자기 사용량을 동시에 씁니다.',
        'es-ES': 'Arena de modelos (Beta, desactivada por defecto): actívala en Ajustes → General → Funciones experimentales y usa Iniciar arena de modelos para dar una misma tarea a entre 2 y 4 modelos, cada uno en su propio worktree. Compara sus cambios lado a lado y fusiona uno, o combina archivos de varios. Cada modelo usa su propia cuota a la vez.',
        'fr-FR': 'Arène de modèles (Beta, désactivée par défaut) : activez-la dans Paramètres → Général → Fonctions expérimentales, puis Lancer l’arène de modèles confie une même tâche à 2 à 4 modèles, chacun dans son propre worktree. Comparez leurs modifications côte à côte, puis fusionnez-en une ou combinez des fichiers de plusieurs. Chaque modèle consomme son propre quota en même temps.',
        'de-DE': 'Modell-Arena (Beta, standardmäßig aus): In Einstellungen → Allgemein → Experimentelle Funktionen einschalten, dann gibt Modell-Arena starten eine Aufgabe an 2 bis 4 Modelle, jedes in seinem eigenen Worktree. Die Änderungen lassen sich nebeneinander vergleichen; danach wird eines gemergt oder Dateien aus mehreren kombiniert. Jedes Modell verbraucht gleichzeitig sein eigenes Kontingent.',
        'pt-BR': 'Arena de modelos (Beta, desativada por padrão): ative em Configurações → Geral → Recursos experimentais e use Iniciar arena de modelos para dar a mesma tarefa a 2 a 4 modelos, cada um no próprio worktree. Compare as mudanças lado a lado e faça merge de uma ou combine arquivos de várias. Cada modelo usa a própria cota ao mesmo tempo.',
        'ru-RU': 'Арена моделей (Beta, по умолчанию выключена): включите её в Настройки → Общие → Экспериментальные функции, затем «Запустить арену моделей» даст одну задачу 2–4 моделям, каждой в своём worktree. Сравните изменения рядом и слейте одно из них или соберите файлы из нескольких. Каждая модель одновременно расходует свой лимит.',
        'vi-VN': 'Đấu trường mô hình (Beta, mặc định tắt): bật trong Cài đặt → Chung → Tính năng thử nghiệm, rồi dùng Bắt đầu đấu trường mô hình để giao cùng một việc cho 2 đến 4 mô hình, mỗi mô hình trong worktree riêng. So sánh thay đổi của chúng cạnh nhau, rồi merge một bản hoặc ghép tệp từ nhiều bản. Mỗi mô hình dùng hạn mức riêng cùng lúc.',
      },
      {
        'zh-TW': 'CLI：Codex 啟動時的更新選單不會再被誤按成更新；Codex 有新版時 Navide 會提示，等所有 Codex 分格都閒置時再更新。新增 Kiro CLI（AWS）分格的最小可用版，尚未用真實的 Kiro 帳號驗證。',
        'en-US': 'CLI agents: Codex’s startup update menu is no longer accepted by mistake, and Navide says when a Codex update is available and updates it once every Codex pane is idle. Kiro CLI (AWS) panes arrive in a minimum version; they have not yet been tried with a real Kiro account.',
        'ja-JP': 'CLI：Codex の起動時の更新メニューが誤って実行されなくなりました。Codex の新バージョンがあると Navide が知らせ、すべての Codex ペインがアイドルのときに更新します。Kiro CLI（AWS）ペインを最小構成で追加しました。実際の Kiro アカウントでの確認はまだです。',
        'zh-CN': 'CLI：Codex 启动时的更新菜单不会再被误按成更新；Codex 有新版本时 Navide 会提示，等所有 Codex 分格都空闲时再更新。新增 Kiro CLI（AWS）分格的最小可用版，尚未用真实的 Kiro 账号验证。',
        'ko-KR': 'CLI: Codex 시작 시 뜨는 업데이트 메뉴가 더 이상 실수로 실행되지 않습니다. Codex 새 버전이 있으면 Navide가 알려 주고, 모든 Codex 패널이 유휴 상태일 때 업데이트합니다. Kiro CLI(AWS) 패널을 최소 기능으로 추가했으며, 실제 Kiro 계정으로는 아직 확인하지 않았습니다.',
        'es-ES': 'CLI: el menú de actualización que Codex muestra al iniciarse ya no se acepta por error, y Navide avisa cuando hay una actualización de Codex y la instala cuando todos los paneles de Codex están inactivos. Llegan los paneles de Kiro CLI (AWS) en una versión mínima; aún no se han probado con una cuenta real de Kiro.',
        'fr-FR': 'CLI : le menu de mise à jour que Codex affiche au démarrage n’est plus accepté par erreur, et Navide signale qu’une mise à jour de Codex est disponible et l’installe quand tous les panneaux Codex sont inactifs. Les panneaux Kiro CLI (AWS) arrivent dans une version minimale ; ils n’ont pas encore été essayés avec un vrai compte Kiro.',
        'de-DE': 'CLI: Das Update-Menü, das Codex beim Start zeigt, wird nicht mehr versehentlich bestätigt. Navide meldet, wenn ein Codex-Update verfügbar ist, und installiert es, sobald alle Codex-Bereiche untätig sind. Kiro CLI (AWS) gibt es als Bereich in einer Minimalversion; mit einem echten Kiro-Konto wurde sie noch nicht ausprobiert.',
        'pt-BR': 'CLI: o menu de atualização que o Codex mostra ao iniciar não é mais aceito por engano, e o Navide avisa quando há uma atualização do Codex e a instala quando todos os painéis do Codex estão ociosos. Chegam os painéis do Kiro CLI (AWS) numa versão mínima; ainda não foram testados com uma conta real do Kiro.',
        'ru-RU': 'CLI: меню обновления, которое Codex показывает при запуске, больше не подтверждается по ошибке; Navide сообщает о доступном обновлении Codex и устанавливает его, когда все панели Codex простаивают. Появились панели Kiro CLI (AWS) в минимальной версии; с настоящим аккаунтом Kiro они ещё не проверены.',
        'vi-VN': 'CLI: menu cập nhật mà Codex hiện lúc khởi động không còn bị chấp nhận nhầm; Navide báo khi có bản cập nhật Codex và cài khi mọi khung Codex đều rảnh. Có khung Kiro CLI (AWS) ở bản tối thiểu; chưa được thử với tài khoản Kiro thật.',
      },
      {
        'zh-TW': '修正：Git 視窗讀不到 repo 狀態時會顯示原因，不再顯示「Not a Git repository」。分格很多時，後端比較不吃 CPU，背景流量也變少。macOS 選單顯示 Navide，內建 pipeline 跟著介面語言，排程存檔後 Agent 控制面板會馬上更新。Telegram 訊息會一直保留到送進分格為止，重新啟動也不會遺失；分格的 CLI 需要重新登入時，訊息最多等 10 分鐘並告知聊天室；bot 的訊息被別的程式取走時，Navide 也會告訴你。',
        'en-US': 'Fixes: the Git window shows why it cannot read a repository instead of "Not a Git repository". The backend uses less CPU and sends less traffic with many panes open. The macOS menu says Navide, built-in pipelines follow the UI language, and a saved schedule shows in the agent control panel at once. Telegram messages are kept until they reach their pane, even across a restart; while a pane’s CLI needs to sign in they wait up to 10 minutes and the chat is told, and Navide tells you when another program took a bot’s messages.',
        'ja-JP': '修正：Git ウィンドウでリポジトリの状態を読めないとき、「Not a Git repository」ではなく理由を表示します。ペインが多いときのバックエンドの CPU 使用率と通信量が減りました。macOS のメニューは Navide と表示され、組み込みパイプラインは UI の言語に従い、保存したスケジュールはエージェントのコントロールパネルにすぐ反映されます。Telegram のメッセージはペインに届くまで保持され、再起動しても失われません。ペインの CLI がサインインし直す必要があるときは最大 10 分待ち、チャットにそのことを伝えます。別のプログラムがボットのメッセージを取得した場合も Navide が知らせます。',
        'zh-CN': '修复：Git 窗口读不到仓库状态时会显示原因，不再显示“Not a Git repository”。分格很多时，后端占用的 CPU 更少，后台流量也更少。macOS 菜单显示 Navide，内置 pipeline 跟随界面语言，计划任务保存后 Agent 控制面板会马上更新。Telegram 消息会一直保留到送进分格为止，重启也不会丢失；分格的 CLI 需要重新登录时，消息最多等 10 分钟并告知聊天；bot 的消息被别的程序取走时，Navide 也会告诉你。',
        'ko-KR': '수정: Git 창이 저장소 상태를 읽지 못하면 "Not a Git repository" 대신 이유를 보여 줍니다. 패널이 많을 때 백엔드의 CPU 사용량과 통신량이 줄었습니다. macOS 메뉴에 Navide가 표시되고, 기본 제공 파이프라인은 UI 언어를 따르며, 저장한 일정은 에이전트 제어판에 바로 나타납니다. Telegram 메시지는 패널에 전달될 때까지 보관되어 다시 시작해도 사라지지 않습니다. 패널의 CLI가 다시 로그인해야 하면 최대 10분 기다리며 채팅에 이를 알리고, 다른 프로그램이 봇의 메시지를 가져가면 Navide가 알려 줍니다.',
        'es-ES': 'Correcciones: la ventana de Git muestra por qué no puede leer un repositorio en lugar de "Not a Git repository". El backend usa menos CPU y genera menos tráfico con muchos paneles abiertos. El menú de macOS dice Navide, los pipelines integrados siguen el idioma de la interfaz y una programación guardada aparece al instante en el panel de control del agente. Los mensajes de Telegram se guardan hasta llegar a su panel, incluso tras un reinicio; si el CLI de un panel necesita iniciar sesión, esperan hasta 10 minutos y se avisa al chat, y Navide te avisa cuando otro programa se llevó los mensajes de un bot.',
        'fr-FR': 'Corrections : la fenêtre Git indique pourquoi elle ne peut pas lire un dépôt au lieu d’afficher « Not a Git repository ». Le backend consomme moins de CPU et génère moins de trafic avec de nombreux panneaux ouverts. Le menu macOS affiche Navide, les pipelines intégrés suivent la langue de l’interface et une planification enregistrée apparaît aussitôt dans le panneau de contrôle de l’agent. Les messages Telegram sont conservés jusqu’à leur panneau, même après un redémarrage ; quand le CLI d’un panneau doit se reconnecter, ils attendent jusqu’à 10 minutes et le chat est prévenu, et Navide vous signale quand un autre programme a récupéré les messages d’un bot.',
        'de-DE': 'Korrekturen: Das Git-Fenster zeigt, warum es ein Repository nicht lesen kann, statt „Not a Git repository“. Das Backend braucht bei vielen offenen Bereichen weniger CPU und erzeugt weniger Datenverkehr. Das macOS-Menü zeigt Navide, eingebaute Pipelines folgen der UI-Sprache, und ein gespeicherter Zeitplan erscheint sofort im Steuerbereich des Agenten. Telegram-Nachrichten bleiben erhalten, bis sie ihren Bereich erreichen, auch über einen Neustart hinweg; muss sich die CLI eines Bereichs neu anmelden, warten sie bis zu 10 Minuten und der Chat wird informiert, und Navide meldet, wenn ein anderes Programm die Nachrichten eines Bots abgeholt hat.',
        'pt-BR': 'Correções: a janela do Git mostra por que não consegue ler um repositório em vez de "Not a Git repository". O backend usa menos CPU e gera menos tráfego com muitos painéis abertos. O menu do macOS mostra Navide, os pipelines integrados seguem o idioma da interface e um agendamento salvo aparece na hora no painel de controle do agente. As mensagens do Telegram são guardadas até chegarem ao painel, mesmo após reiniciar; quando a CLI de um painel precisa entrar de novo, elas esperam até 10 minutos e o chat é avisado, e o Navide avisa quando outro programa pegou as mensagens de um bot.',
        'ru-RU': 'Исправления: окно Git показывает, почему не может прочитать репозиторий, вместо «Not a Git repository». При большом числе панелей бэкенд меньше нагружает CPU и создаёт меньше трафика. Меню macOS называется Navide, встроенные конвейеры следуют языку интерфейса, а сохранённое расписание сразу появляется в панели управления агента. Сообщения Telegram хранятся, пока не дойдут до своей панели, даже после перезапуска; если CLI панели нужно войти заново, они ждут до 10 минут, а чат получает уведомление, и Navide сообщает, когда сообщения бота забрала другая программа.',
        'vi-VN': 'Sửa lỗi: cửa sổ Git cho biết vì sao không đọc được repository thay vì hiện "Not a Git repository". Backend dùng ít CPU hơn và tạo ít lưu lượng hơn khi mở nhiều khung. Menu macOS hiện Navide, các pipeline có sẵn theo ngôn ngữ giao diện, và lịch đã lưu hiện ngay trong bảng điều khiển của agent. Tin nhắn Telegram được giữ cho đến khi tới khung của nó, kể cả sau khi khởi động lại; khi CLI của khung cần đăng nhập lại, tin nhắn chờ tối đa 10 phút và cuộc trò chuyện được báo, và Navide báo cho bạn khi một chương trình khác đã lấy tin nhắn của bot.',
      },
    ],
  },
  {
    version: '0.2.41',
    title: {
      'zh-TW': 'macOS 與 Linux 上的 Git 功能恢復正常',
      'en-US': 'Git Works Again on macOS and Linux',
      'ja-JP': 'macOS と Linux で Git 機能が元どおり動くように',
      'zh-CN': 'macOS 与 Linux 上的 Git 功能恢复正常',
      'ko-KR': 'macOS와 Linux에서 Git 기능이 다시 정상 작동',
      'es-ES': 'Git vuelve a funcionar en macOS y Linux',
      'fr-FR': 'Git fonctionne de nouveau sous macOS et Linux',
      'de-DE': 'Git funktioniert unter macOS und Linux wieder',
      'pt-BR': 'O Git volta a funcionar no macOS e no Linux',
      'ru-RU': 'Git снова работает на macOS и Linux',
      'vi-VN': 'Git hoạt động trở lại trên macOS và Linux',
    },
    highlights: [
      {
        'zh-TW': '修正：從 0.2.32 起，macOS 和 Linux 版會把正常的 repo 顯示成「Not a Git repository」，Git 外掛、git 監看、commit 訊息、gh／glab 和 shell 指令都會失敗。現在這些功能都恢復正常；Windows 不受影響。',
        'en-US': 'Fix: since 0.2.32, the macOS and Linux versions showed a real repository as "Not a Git repository", and the Git plugin, Git watching, commit messages, gh/glab and shell commands all failed. They all work again; Windows was not affected.',
        'ja-JP': '修正：0.2.32 以降、macOS 版と Linux 版では正常なリポジトリが「Not a Git repository」と表示され、Git プラグイン、Git の監視、コミットメッセージ、gh／glab とシェルコマンドがすべて失敗していました。これらはすべて元どおり動きます。Windows には影響ありません。',
        'zh-CN': '修复：从 0.2.32 起，macOS 和 Linux 版会把正常的仓库显示成“Not a Git repository”，Git 插件、Git 监视、commit 信息、gh/glab 和 shell 命令都会失败。现在这些功能都恢复正常；Windows 不受影响。',
        'ko-KR': '수정: 0.2.32부터 macOS와 Linux 버전에서 정상 저장소가 "Not a Git repository"로 표시되고, Git 플러그인, Git 감시, 커밋 메시지, gh/glab과 셸 명령이 모두 실패했습니다. 이제 모두 다시 정상 작동하며, Windows는 영향을 받지 않았습니다.',
        'es-ES': 'Corrección: desde la 0.2.32, las versiones de macOS y Linux mostraban un repositorio real como "Not a Git repository", y fallaban el complemento Git, la vigilancia de Git, los mensajes de commit, gh/glab y los comandos de shell. Todo vuelve a funcionar; Windows no se vio afectado.',
        'fr-FR': 'Correction : depuis la 0.2.32, les versions macOS et Linux affichaient un vrai dépôt comme « Not a Git repository », et le plugin Git, la surveillance Git, les messages de commit, gh/glab et les commandes shell échouaient tous. Tout fonctionne de nouveau ; Windows n’était pas concerné.',
        'de-DE': 'Korrektur: Seit 0.2.32 zeigten die macOS- und Linux-Versionen ein echtes Repository als „Not a Git repository“ an, und das Git-Plug-in, die Git-Überwachung, Commit-Nachrichten, gh/glab und Shell-Befehle schlugen alle fehl. Alles funktioniert wieder; Windows war nicht betroffen.',
        'pt-BR': 'Correção: desde a 0.2.32, as versões para macOS e Linux mostravam um repositório real como "Not a Git repository", e o plug-in Git, o monitoramento do Git, as mensagens de commit, gh/glab e os comandos de shell falhavam. Tudo volta a funcionar; o Windows não foi afetado.',
        'ru-RU': 'Исправление: начиная с 0.2.32 версии для macOS и Linux показывали настоящий репозиторий как «Not a Git repository», а плагин Git, отслеживание Git, сообщения коммитов, gh/glab и команды оболочки не работали. Теперь всё снова работает; Windows это не затронуло.',
        'vi-VN': 'Sửa lỗi: từ 0.2.32, bản macOS và Linux hiển thị một repository bình thường là "Not a Git repository", và plugin Git, theo dõi Git, thông điệp commit, gh/glab cùng các lệnh shell đều thất bại. Nay tất cả đã hoạt động trở lại; Windows không bị ảnh hưởng.',
      },
    ],
  },
  {
    version: '0.2.40',
    title: {
      'zh-TW': 'Hermes 與 OpenClaw 的 Agent 分格、Navide 外掛控管，以及用 MCP 切換模型',
      'en-US': 'Agent Panes for Hermes and OpenClaw, Plugin Controls and Model Switching over MCP',
      'ja-JP': 'Hermes と OpenClaw のエージェントペイン、Navide プラグインの管理、MCP からのモデル切り替え',
      'zh-CN': 'Hermes 与 OpenClaw 的 Agent 分格、Navide 插件管控，以及通过 MCP 切换模型',
      'ko-KR': 'Hermes와 OpenClaw의 Agent 패널, Navide 플러그인 관리, MCP로 모델 전환',
      'es-ES': 'Paneles de agente para Hermes y OpenClaw, control de complementos y cambio de modelo por MCP',
      'fr-FR': 'Panneaux d’agent pour Hermes et OpenClaw, contrôle des plugins et changement de modèle par MCP',
      'de-DE': 'Agent-Bereiche für Hermes und OpenClaw, Kontrolle über Plug-ins und Modellwechsel per MCP',
      'pt-BR': 'Painéis de agente para Hermes e OpenClaw, controle de plug-ins e troca de modelo via MCP',
      'ru-RU': 'Панели агентов для Hermes и OpenClaw, управление плагинами и смена модели через MCP',
      'vi-VN': 'Khung agent cho Hermes và OpenClaw, kiểm soát plugin và đổi mô hình qua MCP',
    },
    highlights: [
      {
        'zh-TW': 'Agent 分格：Hermes Agent 和 OpenClaw 分格重新開啟時會接續原本的對話，也會回報回合結束；Hermes 分格還會統計 token。它們有自己的標題列和控制面板，顯示狀態、綁定的聊天室、指向這個 Agent 的排程，以及最近的記憶檔案。「設定 → Agent」列出每個 Agent 的聊天室、排程和記憶資料夾。目前兩者都還不能指定模型開啟，也還不讀待辦。',
        'en-US': 'Agent panes: Hermes Agent and OpenClaw panes now resume their conversation when reopened and report when a turn ends, and Hermes panes count tokens. They get their own header and a control panel with the status, the bound channel, the schedules that target the agent and its latest memory files. Settings → Agents lists every agent with its channel, schedules and memory folder. Neither can be opened with a model yet, and todos are not read yet.',
        'ja-JP': 'エージェントペイン：Hermes Agent と OpenClaw のペインは、開き直すと元の会話を再開し、ターンの終了を報告するようになりました。Hermes のペインはトークンも集計します。専用のヘッダーとコントロールパネルがあり、状態、紐づいたチャット、そのエージェント宛てのスケジュール、最近のメモリファイルを表示します。「設定 → エージェント」には、各エージェントのチャット、スケジュール、メモリフォルダーが一覧表示されます。どちらもまだモデルを指定して開くことはできず、ToDo もまだ読み込みません。',
        'zh-CN': 'Agent 分格：Hermes Agent 和 OpenClaw 分格重新打开时会接续原来的对话，也会报告回合结束；Hermes 分格还会统计 token。它们有自己的标题栏和控制面板，显示状态、绑定的聊天室、指向这个 Agent 的计划任务，以及最近的记忆文件。“设置 → Agent”列出每个 Agent 的聊天室、计划任务和记忆文件夹。目前两者都还不能指定模型打开，也还不读取待办。',
        'ko-KR': 'Agent 패널: Hermes Agent와 OpenClaw 패널은 다시 열면 이전 대화를 이어 가고 턴이 끝나면 알려 줍니다. Hermes 패널은 토큰도 집계합니다. 전용 헤더와 제어판이 있어 상태, 연결된 채널, 이 에이전트를 대상으로 하는 일정, 최근 메모리 파일을 보여 줍니다. 설정 → Agent에는 각 에이전트의 채널, 일정, 메모리 폴더가 나열됩니다. 아직 둘 다 모델을 지정해 열 수 없고, 할 일도 아직 읽지 않습니다.',
        'es-ES': 'Paneles de agente: los paneles de Hermes Agent y OpenClaw ahora retoman su conversación al reabrirse e informan cuando termina un turno, y los de Hermes cuentan tokens. Tienen su propia cabecera y un panel de control con el estado, el canal vinculado, las programaciones dirigidas al agente y sus archivos de memoria más recientes. Ajustes → Agentes lista cada agente con su canal, programaciones y carpeta de memoria. Ninguno puede abrirse todavía con un modelo, y las tareas pendientes aún no se leen.',
        'fr-FR': 'Panneaux d’agent : les panneaux Hermes Agent et OpenClaw reprennent désormais leur conversation à la réouverture et signalent la fin de chaque tour, et ceux d’Hermes comptent les tokens. Ils ont leur propre en-tête et un panneau de contrôle avec l’état, le canal lié, les planifications qui visent l’agent et ses derniers fichiers de mémoire. Paramètres → Agents IA liste chaque agent avec son canal, ses planifications et son dossier de mémoire. Aucun des deux ne s’ouvre encore avec un modèle choisi, et les tâches ne sont pas encore lues.',
        'de-DE': 'Agent-Bereiche: Hermes-Agent- und OpenClaw-Bereiche setzen beim erneuten Öffnen ihr Gespräch fort und melden das Ende eines Durchgangs; Hermes-Bereiche zählen außerdem Tokens. Sie haben eine eigene Kopfzeile und ein Bedienfeld mit Status, verbundenem Kanal, den Zeitplänen für den Agenten und seinen neuesten Speicherdateien. Einstellungen → Agenten listet jeden Agenten mit Kanal, Zeitplänen und Speicherordner. Beide lassen sich noch nicht mit einem Modell öffnen, und Aufgaben werden noch nicht gelesen.',
        'pt-BR': 'Painéis de agente: os painéis do Hermes Agent e do OpenClaw agora retomam a conversa ao serem reabertos e avisam quando um turno termina, e os do Hermes contam tokens. Eles têm cabeçalho próprio e um painel de controle com o status, o canal vinculado, os agendamentos que miram o agente e seus arquivos de memória mais recentes. Configurações → Agentes lista cada agente com canal, agendamentos e pasta de memória. Nenhum dos dois pode ser aberto com um modelo ainda, e as tarefas ainda não são lidas.',
        'ru-RU': 'Панели агентов: панели Hermes Agent и OpenClaw теперь продолжают разговор при повторном открытии и сообщают о завершении хода, а панели Hermes ещё и считают токены. У них свой заголовок и панель управления со статусом, привязанным каналом, расписаниями для агента и последними файлами памяти. В разделе «Настройки → Агенты» перечислены все агенты с их каналом, расписаниями и папкой памяти. Пока ни один из них нельзя открыть с выбранной моделью, и задачи ещё не читаются.',
        'vi-VN': 'Khung agent: khung Hermes Agent và OpenClaw nay tiếp tục cuộc trò chuyện khi mở lại và báo khi một lượt kết thúc; khung Hermes còn đếm token. Chúng có thanh tiêu đề riêng và bảng điều khiển hiển thị trạng thái, kênh đã liên kết, lịch hẹn nhắm tới agent và các tệp bộ nhớ gần nhất. Cài đặt → Agent liệt kê từng agent cùng kênh, lịch hẹn và thư mục bộ nhớ. Cả hai chưa mở được với mô hình chỉ định, và danh sách việc cần làm chưa được đọc.',
      },
      {
        'zh-TW': 'Navide 外掛：「設定 → Navide 外掛 → 已安裝」開頭多了活動總覽，列出每個外掛的呼叫、連線的網路主機和失敗次數。你可以從活動總覽、狀態列、綁定的聊天室或 Agent 停止某個第三方外掛，也能一次全部停止；外掛的檔案和資料都會保留。第三方外掛行為異常時，Navide 也會自動暫停它並告訴你原因。自動暫停預設開啟，可在活動總覽關閉。',
        'en-US': 'Navide plugins: Settings → Navide Plugins → Installed opens with an Activity monitor showing every plugin’s calls, network hosts and failures. You can stop a third-party plugin, or all of them at once, from the monitor, the status bar, a bound chat or an agent; its files and data stay. Navide also pauses a third-party plugin on its own when it behaves unusually, and tells you why. Automatic pauses are on by default and can be turned off on the monitor.',
        'ja-JP': 'Navide プラグイン：「設定 → Navide プラグイン → インストール済み」の冒頭にアクティビティ一覧が加わり、各プラグインの呼び出し、接続したネットワークホスト、失敗回数を表示します。サードパーティのプラグインは、アクティビティ一覧、ステータスバー、紐づいたチャット、エージェントのいずれからでも個別に、または一括で停止でき、ファイルとデータは残ります。サードパーティのプラグインの動作がおかしいときは、Navide が自動で一時停止し、理由を知らせます。自動一時停止は既定でオンで、アクティビティ一覧でオフにできます。',
        'zh-CN': 'Navide 插件：“设置 → Navide 插件 → 已安装”开头新增活动总览，列出每个插件的调用、连接的网络主机和失败次数。你可以从活动总览、状态栏、绑定的聊天室或 Agent 停止某个第三方插件，也能一次全部停止；插件的文件和数据都会保留。第三方插件行为异常时，Navide 也会自动暂停它并告诉你原因。自动暂停默认开启，可在活动总览中关闭。',
        'ko-KR': 'Navide 플러그인: 설정 → Navide 플러그인 → 설치됨 맨 위에 활동 개요가 생겨 각 플러그인의 호출, 연결한 네트워크 호스트, 실패 횟수를 보여 줍니다. 서드파티 플러그인은 활동 개요, 상태 표시줄, 연결된 채팅, 에이전트 어디서든 하나씩 또는 한꺼번에 중지할 수 있으며 파일과 데이터는 그대로 남습니다. 서드파티 플러그인이 이상하게 동작하면 Navide가 스스로 일시 중지하고 이유를 알려 줍니다. 자동 일시 중지는 기본적으로 켜져 있으며 활동 개요에서 끌 수 있습니다.',
        'es-ES': 'Complementos de Navide: Ajustes → Complementos de Navide → Instalados se abre con el Resumen de actividad, que muestra las llamadas, los hosts de red y los fallos de cada complemento. Puedes detener un complemento de terceros, o todos a la vez, desde el Resumen de actividad, la barra de estado, un chat vinculado o un agente; sus archivos y datos se conservan. Navide también pausa por su cuenta un complemento de terceros que se comporta de forma anómala y te dice por qué. Las pausas automáticas vienen activadas y se pueden desactivar en el Resumen de actividad.',
        'fr-FR': 'Plugins Navide : Paramètres → Plugins Navide → Installés s’ouvre sur la Vue d’ensemble de l’activité, qui montre les appels, les hôtes réseau et les échecs de chaque plugin. Vous pouvez arrêter un plugin tiers, ou tous à la fois, depuis la Vue d’ensemble de l’activité, la barre d’état, un chat lié ou un agent ; ses fichiers et ses données restent. Navide met aussi en pause de lui-même un plugin tiers au comportement inhabituel et vous dit pourquoi. Les pauses automatiques sont activées par défaut et se désactivent dans la Vue d’ensemble de l’activité.',
        'de-DE': 'Navide-Plug-ins: Einstellungen → Navide-Plug-ins → Installiert beginnt mit der Aktivitätsübersicht, die Aufrufe, Netzwerk-Hosts und Fehler jedes Plug-ins zeigt. Ein Drittanbieter-Plug-in, oder alle auf einmal, lässt sich über die Aktivitätsübersicht, die Statusleiste, einen verbundenen Chat oder einen Agenten stoppen; Dateien und Daten bleiben erhalten. Verhält sich ein Drittanbieter-Plug-in auffällig, pausiert Navide es selbst und nennt den Grund. Automatische Pausen sind standardmäßig an und lassen sich in der Aktivitätsübersicht ausschalten.',
        'pt-BR': 'Plug-ins do Navide: Configurações → Plug-ins do Navide → Instalados abre com a Visão geral da atividade, que mostra chamadas, hosts de rede e falhas de cada plug-in. Você pode parar um plug-in de terceiros, ou todos de uma vez, pela Visão geral da atividade, pela barra de status, por um chat vinculado ou por um agente; os arquivos e dados dele ficam. O Navide também pausa sozinho um plug-in de terceiros que se comporta de forma incomum e diz o motivo. As pausas automáticas vêm ligadas e podem ser desligadas na Visão geral da atividade.',
        'ru-RU': 'Плагины Navide: раздел «Настройки → Плагины Navide → Установленные» открывается разделом «Обзор активности», где видны вызовы, сетевые хосты и сбои каждого плагина. Сторонний плагин, или все сразу, можно остановить из раздела «Обзор активности», строки состояния, привязанного чата или агентом; его файлы и данные сохраняются. Navide также сам приостанавливает сторонний плагин, который ведёт себя необычно, и объясняет причину. Автоматические паузы включены по умолчанию и отключаются в разделе «Обзор активности».',
        'vi-VN': 'Plugin Navide: Cài đặt → Plugin Navide → Đã cài nay mở đầu bằng Tổng quan hoạt động, hiển thị lệnh gọi, máy chủ mạng và số lần lỗi của từng plugin. Bạn có thể dừng một plugin bên thứ ba, hoặc tất cả cùng lúc, từ Tổng quan hoạt động, thanh trạng thái, cuộc trò chuyện đã liên kết hoặc agent; tệp và dữ liệu của plugin vẫn được giữ. Navide cũng tự tạm dừng plugin bên thứ ba khi nó hoạt động bất thường và cho bạn biết lý do. Tự động tạm dừng mặc định bật và có thể tắt trong Tổng quan hoạt động.',
      },
      {
        'zh-TW': 'MCP：`cli_set_model` 可以切換閒置 CLI 分格的模型。Claude Code 和 Codex 在執行中的工作階段直接切換，對話不中斷；其他 CLI 會以新模型重新啟動並接續同一段對話。`cli_rename_pane` 可以替分格改名，其他分格馬上就能用新名字找到它。在較高的 Linux 視窗裡，Claude 切換模型仍可能重啟分格一次，修正排在 0.2.42。',
        'en-US': 'MCP: `cli_set_model` switches the model of an idle CLI pane. Claude Code and Codex switch inside the running session and keep the conversation; other CLIs restart on the new model and resume the same conversation. `cli_rename_pane` renames a pane, and other panes reach it by the new name at once. In a tall Linux window a Claude switch can still restart the pane once; a fix is planned for 0.2.42.',
        'ja-JP': 'MCP：`cli_set_model` でアイドル中の CLI ペインのモデルを切り替えられます。Claude Code と Codex は実行中のセッション内で切り替わり、会話は途切れません。ほかの CLI は新しいモデルで再起動し、同じ会話を再開します。`cli_rename_pane` でペインの名前を変えると、ほかのペインはすぐに新しい名前で届くようになります。縦に長い Linux のウィンドウでは、Claude の切り替えでペインが一度再起動することがあり、0.2.42 で修正予定です。',
        'zh-CN': 'MCP：`cli_set_model` 可以切换空闲 CLI 分格的模型。Claude Code 和 Codex 在运行中的会话里直接切换，对话不中断；其他 CLI 会用新模型重新启动并接续同一段对话。`cli_rename_pane` 可以给分格改名，其他分格马上就能用新名字找到它。在较高的 Linux 窗口里，Claude 切换模型仍可能重启分格一次，修复计划在 0.2.42。',
        'ko-KR': 'MCP: `cli_set_model`로 유휴 상태인 CLI 패널의 모델을 바꿀 수 있습니다. Claude Code와 Codex는 실행 중인 세션 안에서 바뀌어 대화가 이어지고, 다른 CLI는 새 모델로 다시 시작해 같은 대화를 이어 갑니다. `cli_rename_pane`으로 패널 이름을 바꾸면 다른 패널이 곧바로 새 이름으로 찾을 수 있습니다. 세로로 긴 Linux 창에서는 Claude 모델 전환 시 패널이 한 번 다시 시작될 수 있으며, 0.2.42에서 고칠 예정입니다.',
        'es-ES': 'MCP: `cli_set_model` cambia el modelo de un panel de CLI inactivo. Claude Code y Codex cambian dentro de la sesión en curso y conservan la conversación; las demás CLI se reinician con el nuevo modelo y retoman la misma conversación. `cli_rename_pane` renombra un panel, y los demás lo encuentran por el nuevo nombre al instante. En una ventana alta de Linux, un cambio de Claude todavía puede reiniciar el panel una vez; la corrección está prevista para 0.2.42.',
        'fr-FR': 'MCP : `cli_set_model` change le modèle d’un panneau CLI inactif. Claude Code et Codex changent dans la session en cours et gardent la conversation ; les autres CLI redémarrent sur le nouveau modèle et reprennent la même conversation. `cli_rename_pane` renomme un panneau, et les autres panneaux le joignent aussitôt sous son nouveau nom. Dans une fenêtre Linux haute, un changement de Claude peut encore redémarrer le panneau une fois ; un correctif est prévu pour 0.2.42.',
        'de-DE': 'MCP: `cli_set_model` wechselt das Modell eines untätigen CLI-Bereichs. Claude Code und Codex wechseln in der laufenden Sitzung und behalten das Gespräch; andere CLIs starten mit dem neuen Modell neu und setzen dasselbe Gespräch fort. `cli_rename_pane` benennt einen Bereich um, und andere Bereiche erreichen ihn sofort unter dem neuen Namen. In einem hohen Linux-Fenster kann ein Claude-Wechsel den Bereich noch einmal neu starten; die Korrektur ist für 0.2.42 geplant.',
        'pt-BR': 'MCP: `cli_set_model` troca o modelo de um painel de CLI ocioso. O Claude Code e o Codex trocam dentro da sessão em andamento e mantêm a conversa; as outras CLIs reiniciam com o novo modelo e retomam a mesma conversa. `cli_rename_pane` renomeia um painel, e os outros painéis o encontram pelo novo nome na hora. Numa janela alta do Linux, uma troca do Claude ainda pode reiniciar o painel uma vez; a correção está prevista para a 0.2.42.',
        'ru-RU': 'MCP: `cli_set_model` меняет модель простаивающей панели CLI. Claude Code и Codex переключаются внутри текущего сеанса и сохраняют разговор; другие CLI перезапускаются с новой моделью и продолжают тот же разговор. `cli_rename_pane` переименовывает панель, и другие панели сразу находят её по новому имени. В высоком окне Linux переключение Claude пока может один раз перезапустить панель; исправление запланировано на 0.2.42.',
        'vi-VN': 'MCP: `cli_set_model` đổi mô hình của khung CLI đang rảnh. Claude Code và Codex đổi ngay trong phiên đang chạy và giữ nguyên cuộc trò chuyện; các CLI khác khởi động lại với mô hình mới và tiếp tục cùng cuộc trò chuyện. `cli_rename_pane` đổi tên khung, và các khung khác tìm thấy nó bằng tên mới ngay lập tức. Trong cửa sổ Linux cao, việc đổi mô hình Claude vẫn có thể khởi động lại khung một lần; bản sửa dự kiến có trong 0.2.42.',
      },
      {
        'zh-TW': '聊天室：從 Telegram 等聊天室傳給正在等權限提示的分格的訊息，不會再被拒絕，而是先保留（每個分格最多 20 則、30 分鐘），等提示回答後依序送進去；用 `/cancel` 可以撤回。聊天室仍然不能替你核准提示。`/status` 也會顯示分格已經等了多久。',
        'en-US': 'Chat channels: a message sent from Telegram or another chat to a pane waiting on a permission prompt is no longer refused. It is kept, up to 20 per pane for 30 minutes, and goes in, in order, once the prompt is answered; `/cancel` withdraws it. A chat still cannot approve the prompt. `/status` also says how long the pane has been waiting.',
        'ja-JP': 'チャット連携：Telegram などのチャットから、権限の確認待ちのペインに送ったメッセージは拒否されなくなりました。ペインごとに最大 20 件、30 分間保持され、確認に答えたあとで順に送られます。`/cancel` で取り消せます。チャットから確認を承認することは引き続きできません。`/status` では、ペインがどれだけ待っているかも表示されます。',
        'zh-CN': '聊天室：从 Telegram 等聊天室发给正在等待权限提示的分格的消息，不会再被拒绝，而是先保留（每个分格最多 20 条、30 分钟），等提示回答后按顺序送入；用 `/cancel` 可以撤回。聊天室仍然不能替你批准提示。`/status` 也会显示分格已经等了多久。',
        'ko-KR': '채널: Telegram 등 채팅에서 권한 확인을 기다리는 패널로 보낸 메시지가 더 이상 거부되지 않습니다. 패널마다 최대 20개를 30분 동안 보관했다가 확인에 답하면 순서대로 보냅니다. `/cancel`로 취소할 수 있습니다. 채팅에서 확인을 승인할 수는 여전히 없습니다. `/status`는 패널이 얼마나 기다렸는지도 알려 줍니다.',
        'es-ES': 'Canales de chat: un mensaje enviado desde Telegram u otro chat a un panel que espera una solicitud de permiso ya no se rechaza. Se guarda, hasta 20 por panel durante 30 minutos, y entra en orden cuando se responde la solicitud; `/cancel` lo retira. Un chat sigue sin poder aprobar la solicitud. `/status` también indica cuánto tiempo lleva esperando el panel.',
        'fr-FR': 'Canaux de discussion : un message envoyé depuis Telegram ou un autre chat à un panneau qui attend une demande d’autorisation n’est plus refusé. Il est conservé, jusqu’à 20 par panneau pendant 30 minutes, et part dans l’ordre une fois la demande traitée ; `/cancel` le retire. Un chat ne peut toujours pas approuver la demande. `/status` indique aussi depuis combien de temps le panneau attend.',
        'de-DE': 'Chat-Kanäle: Eine Nachricht aus Telegram oder einem anderen Chat an einen Bereich, der auf eine Berechtigungsabfrage wartet, wird nicht mehr abgelehnt. Sie wird aufbewahrt, bis zu 20 pro Bereich für 30 Minuten, und geht der Reihe nach hinein, sobald die Abfrage beantwortet ist; `/cancel` zieht sie zurück. Ein Chat kann die Abfrage weiterhin nicht genehmigen. `/status` sagt außerdem, wie lange der Bereich schon wartet.',
        'pt-BR': 'Canais de chat: uma mensagem enviada do Telegram ou de outro chat para um painel que espera uma solicitação de permissão não é mais recusada. Ela fica guardada, até 20 por painel por 30 minutos, e entra em ordem assim que a solicitação é respondida; `/cancel` a retira. Um chat continua sem poder aprovar a solicitação. `/status` também diz há quanto tempo o painel está esperando.',
        'ru-RU': 'Каналы чатов: сообщение из Telegram или другого чата в панель, которая ждёт запроса разрешения, больше не отклоняется. Оно сохраняется, до 20 на панель на 30 минут, и уходит по порядку, когда на запрос ответят; `/cancel` отзывает его. Одобрить запрос из чата по-прежнему нельзя. `/status` теперь также показывает, сколько панель уже ждёт.',
        'vi-VN': 'Kênh trò chuyện: tin nhắn gửi từ Telegram hoặc kênh khác tới khung đang chờ lời nhắc cấp quyền không còn bị từ chối. Tin nhắn được giữ lại, tối đa 20 tin mỗi khung trong 30 phút, và được gửi vào theo thứ tự khi lời nhắc đã được trả lời; `/cancel` để rút lại. Kênh trò chuyện vẫn không thể phê duyệt lời nhắc. `/status` cũng cho biết khung đã chờ bao lâu.',
      },
      {
        'zh-TW': 'Guard：把 `~/.ssh` 裡的檔案用管線傳給網路工具，預設仍然拒絕，但現在可以在「設定 → 安全 → 終端機指令防護 → 豁免：讀取憑證再上傳」把某一整行指令設成豁免。新增豁免要在主視窗確認，所以 Agent 不能自己加；每一行被放行的指令都會記進 Guard 紀錄。',
        'en-US': 'Guard: piping a file from `~/.ssh` into a network tool is still refused by default, but you can now exempt one exact command line in Settings → Security → Terminal command protection → Exemptions: reading a credential and uploading it. Adding one needs your confirmation in the main window, so an agent cannot add it, and every exempted line is written to the Guard log.',
        'ja-JP': 'Guard：`~/.ssh` のファイルをパイプでネットワークツールに渡すコマンドは既定で引き続き拒否されますが、「設定 → セキュリティ → ターミナルコマンド保護 → 除外：認証情報を読み取ってアップロード」で、特定のコマンド行を丸ごと除外できるようになりました。除外の追加にはメインウィンドウでの確認が必要なので、エージェントが自分で追加することはできません。除外で通った行はすべて Guard のログに記録されます。',
        'zh-CN': 'Guard：把 `~/.ssh` 里的文件通过管道传给网络工具，默认仍然拒绝，但现在可以在“设置 → 安全 → 终端指令防护 → 豁免：读取凭据再上传”把某一整行命令设为豁免。添加豁免需要在主窗口确认，所以 Agent 不能自己添加；每一行被放行的命令都会记入 Guard 日志。',
        'ko-KR': 'Guard: `~/.ssh`의 파일을 파이프로 네트워크 도구에 넘기는 명령은 기본적으로 계속 거부되지만, 이제 설정 → 보안 → 터미널 명령 보호 → 예외: 자격 증명을 읽어 업로드에서 정확한 명령 한 줄을 예외로 둘 수 있습니다. 예외를 추가하려면 메인 창에서 확인해야 하므로 에이전트가 직접 추가할 수 없고, 예외로 통과한 모든 줄은 Guard 로그에 기록됩니다.',
        'es-ES': 'Guard: canalizar un archivo de `~/.ssh` hacia una herramienta de red sigue rechazándose de forma predeterminada, pero ahora puedes eximir una línea de comando exacta en Ajustes → Seguridad → Protección de comandos del terminal → Exenciones: leer una credencial y subirla. Añadir una requiere tu confirmación en la ventana principal, así que un agente no puede añadirla, y cada línea eximida queda registrada en el registro de Guard.',
        'fr-FR': 'Guard : envoyer par un tube un fichier de `~/.ssh` vers un outil réseau reste refusé par défaut, mais vous pouvez désormais exempter une ligne de commande exacte dans Paramètres → Sécurité → Protection des commandes du terminal → Exemptions : lire un identifiant puis l’envoyer. En ajouter une demande votre confirmation dans la fenêtre principale, un agent ne peut donc pas le faire, et chaque ligne exemptée est inscrite au journal de Guard.',
        'de-DE': 'Guard: Eine Datei aus `~/.ssh` per Pipe an ein Netzwerkwerkzeug zu geben, wird standardmäßig weiter abgelehnt, doch jetzt lässt sich eine genaue Befehlszeile freigeben: Einstellungen → Sicherheit → Schutz vor Terminalbefehlen → Ausnahmen – Anmeldeinformationen lesen und hochladen. Eine Ausnahme hinzuzufügen erfordert deine Bestätigung im Hauptfenster, ein Agent kann es also nicht, und jede freigegebene Zeile wird im Guard-Protokoll festgehalten.',
        'pt-BR': 'Guard: canalizar um arquivo de `~/.ssh` para uma ferramenta de rede continua recusado por padrão, mas agora você pode isentar uma linha de comando exata em Configurações → Segurança → Proteção de comandos do terminal → Isenções: ler uma credencial e enviá-la. Adicionar uma exige sua confirmação na janela principal, então um agente não consegue adicioná-la, e cada linha isenta fica registrada no log do Guard.',
        'ru-RU': 'Guard: передача файла из `~/.ssh` по конвейеру в сетевой инструмент по-прежнему запрещена по умолчанию, но теперь точную командную строку можно сделать исключением в разделе «Настройки → Безопасность → Защита команд терминала → Исключения: чтение учётных данных и их отправка». Добавление требует вашего подтверждения в главном окне, поэтому агент не может сделать это сам, а каждая пропущенная строка записывается в журнал Guard.',
        'vi-VN': 'Guard: chuyển tệp trong `~/.ssh` qua đường ống tới công cụ mạng vẫn bị từ chối theo mặc định, nhưng nay bạn có thể miễn trừ cho đúng một dòng lệnh trong Cài đặt → Bảo mật → Bảo vệ lệnh terminal → Miễn trừ: đọc thông tin xác thực rồi tải lên. Thêm miễn trừ cần bạn xác nhận trong cửa sổ chính, nên agent không thể tự thêm, và mọi dòng được cho qua đều được ghi vào nhật ký Guard.',
      },
      {
        'zh-TW': '修正：Agent 和終端機分格拿回你自己的暫存目錄（`TMPDIR`，Windows 上還有 `TMP`／`TEMP`），不再沿用 Navide 後端那個路徑含空格的資料夾。後端改成以資料夾形式安裝，系統的暫存清理不會再讓連續執行好幾天的 Navide 的 MCP 工作階段失效；macOS 上的 App 因此大了約 60 MB。磁碟很慢時啟動 Pipeline 不會再讓 Navide 卡住；Claude 或 Codex 分格沒有理會的 STOP 現在會顯示「STOP 未生效」。',
        'en-US': 'Fixes: agent and terminal panes get your own temp directory back (`TMPDIR`, and `TMP`/`TEMP` on Windows) instead of Navide’s backend folder, whose path has a space in it. The backend is now installed as a folder of files, so the system’s temp cleaner can no longer break MCP sessions on a Navide that has run for days; the app is about 60 MB larger on macOS. Starting a pipeline no longer freezes Navide when the disk is slow. A STOP that did not interrupt a Claude or Codex pane now shows “STOP not applied”.',
        'ja-JP': '修正：エージェントとターミナルのペインに、あなた自身の一時ディレクトリ（`TMPDIR`、Windows では `TMP`／`TEMP` も）が戻りました。パスに空白を含む Navide のバックエンド用フォルダーは使わなくなります。バックエンドはフォルダー形式でインストールされるようになり、何日も動かしている Navide で、システムの一時ファイル掃除によって MCP セッションが壊れることはなくなりました。そのぶん macOS では App が約 60 MB 大きくなります。ディスクが遅いときにパイプラインを開始しても Navide が固まらなくなり、Claude や Codex のペインが反応しなかった STOP には「STOP 未反映」と表示されます。',
        'zh-CN': '修复：Agent 和终端分格拿回你自己的临时目录（`TMPDIR`，Windows 上还有 `TMP`/`TEMP`），不再沿用 Navide 后端那个路径含空格的文件夹。后端改为以文件夹形式安装，系统的临时文件清理不会再让连续运行好几天的 Navide 的 MCP 会话失效；macOS 上的 App 因此大了约 60 MB。磁盘很慢时启动 Pipeline 不会再让 Navide 卡住；Claude 或 Codex 分格没有响应的 STOP 现在会显示“STOP 未生效”。',
        'ko-KR': '수정: 에이전트와 터미널 패널이 Navide 백엔드 폴더(경로에 공백이 있음) 대신 사용자 자신의 임시 디렉터리(`TMPDIR`, Windows에서는 `TMP`/`TEMP`도)를 다시 받습니다. 백엔드는 이제 폴더 형태로 설치되어, 며칠씩 켜 둔 Navide에서 시스템의 임시 파일 정리가 MCP 세션을 망가뜨리지 않습니다. 그 대신 macOS에서 앱이 약 60MB 커집니다. 디스크가 느릴 때 파이프라인을 시작해도 Navide가 멈추지 않으며, Claude 또는 Codex 패널이 반응하지 않은 STOP에는 “STOP 미적용”이 표시됩니다.',
        'es-ES': 'Correcciones: los paneles de agente y de terminal recuperan tu propio directorio temporal (`TMPDIR`, y `TMP`/`TEMP` en Windows) en lugar de la carpeta del backend de Navide, cuya ruta tiene un espacio. El backend ahora se instala como una carpeta de archivos, así que el limpiador de temporales del sistema ya no puede romper las sesiones MCP de un Navide que lleva días abierto; la aplicación ocupa unos 60 MB más en macOS. Iniciar un pipeline ya no congela Navide cuando el disco va lento, y un STOP que no interrumpió un panel de Claude o Codex ahora muestra «STOP sin efecto».',
        'fr-FR': 'Corrections : les panneaux d’agent et de terminal retrouvent votre propre dossier temporaire (`TMPDIR`, et `TMP`/`TEMP` sous Windows) au lieu du dossier du backend de Navide, dont le chemin contient une espace. Le backend s’installe désormais sous forme de dossier, si bien que le nettoyage des fichiers temporaires du système ne peut plus casser les sessions MCP d’un Navide ouvert depuis des jours ; l’application pèse environ 60 Mo de plus sous macOS. Lancer un pipeline ne fige plus Navide quand le disque est lent, et un STOP qui n’a pas interrompu un panneau Claude ou Codex affiche désormais « STOP sans effet ».',
        'de-DE': 'Korrekturen: Agent- und Terminal-Bereiche bekommen wieder dein eigenes Temp-Verzeichnis (`TMPDIR`, unter Windows auch `TMP`/`TEMP`) statt des Backend-Ordners von Navide, dessen Pfad ein Leerzeichen enthält. Das Backend wird jetzt als Ordner installiert, sodass die Temp-Bereinigung des Systems die MCP-Sitzungen eines seit Tagen laufenden Navide nicht mehr beschädigen kann; die App ist unter macOS dafür etwa 60 MB größer. Ein Pipeline-Start friert Navide bei langsamer Festplatte nicht mehr ein, und ein STOP, das einen Claude- oder Codex-Bereich nicht unterbrochen hat, zeigt jetzt „STOP nicht wirksam“.',
        'pt-BR': 'Correções: os painéis de agente e de terminal voltam a usar o seu próprio diretório temporário (`TMPDIR`, e `TMP`/`TEMP` no Windows) em vez da pasta do backend do Navide, cujo caminho tem um espaço. O backend agora é instalado como uma pasta de arquivos, então a limpeza de temporários do sistema não consegue mais quebrar as sessões MCP de um Navide aberto há dias; o app fica cerca de 60 MB maior no macOS. Iniciar um pipeline não trava mais o Navide quando o disco está lento, e um STOP que não interrompeu um painel do Claude ou do Codex agora mostra “STOP sem efeito”.',
        'ru-RU': 'Исправления: панели агентов и терминалов снова получают ваш собственный временный каталог (`TMPDIR`, а в Windows также `TMP`/`TEMP`) вместо папки бэкенда Navide, в пути которой есть пробел. Бэкенд теперь устанавливается папкой с файлами, поэтому системная очистка временных файлов больше не ломает сеансы MCP у Navide, работающего несколько дней; на macOS приложение стало примерно на 60 МБ больше. Запуск пайплайна больше не замораживает Navide при медленном диске, а STOP, который не прервал панель Claude или Codex, теперь показывает «STOP не сработал».',
        'vi-VN': 'Sửa lỗi: khung agent và terminal được trả lại thư mục tạm của chính bạn (`TMPDIR`, và `TMP`/`TEMP` trên Windows) thay vì thư mục backend của Navide có dấu cách trong đường dẫn. Backend nay được cài dưới dạng thư mục tệp, nên trình dọn tệp tạm của hệ thống không còn làm hỏng phiên MCP của Navide đã chạy nhiều ngày; ứng dụng trên macOS lớn hơn khoảng 60 MB. Bắt đầu pipeline không còn làm Navide đứng khi ổ đĩa chậm, và lệnh STOP không ngắt được khung Claude hoặc Codex nay hiển thị “STOP chưa có hiệu lực”.',
      },
    ],
  },
  {
    version: '0.2.39',
    title: {
      'zh-TW': 'Navide 外掛能做更多事、依模型與帳號看花費，Agent 也能管理聊天室',
      'en-US': 'More for Navide Plugins, Costs by Model and Account, and Agents That Manage Channels',
      'ja-JP': 'Navide プラグインの機能拡充、モデル別・アカウント別の費用、チャット連携を扱えるエージェント',
      'zh-CN': 'Navide 插件能做更多事、按模型与账号查看费用，Agent 也能管理聊天室',
      'ko-KR': '더 많은 일을 하는 Navide 플러그인, 모델별·계정별 비용, 채널을 다루는 에이전트',
      'es-ES': 'Más posibilidades para los complementos de Navide, costes por modelo y cuenta, y agentes que gestionan Channels',
      'fr-FR': 'Plus de possibilités pour les plugins Navide, coûts par modèle et par compte, et des agents qui gèrent les canaux',
      'de-DE': 'Mehr für Navide-Plug-ins, Kosten nach Modell und Konto und Agenten, die Kanäle verwalten',
      'pt-BR': 'Mais recursos para plug-ins do Navide, custos por modelo e conta, e agentes que gerenciam canais',
      'ru-RU': 'Больше возможностей для плагинов Navide, расходы по моделям и аккаунтам и агенты, управляющие каналами',
      'vi-VN': 'Plugin Navide làm được nhiều hơn, chi phí theo mô hình và tài khoản, và agent quản lý kênh',
    },
    highlights: [
      {
        'zh-TW': 'Navide 外掛：外掛現在可以把自己的 API key 存在這台電腦（加密保存、不同步、不會回傳給 Agent），宣告會用到的網路主機和程式，訂閱 Navide 事件，在狀態列和右鍵選單加項目，當作 Pipeline 節點，也能互相呼叫。安裝前的說明卡會逐項列出。外掛畫面發出的每個網路請求都記在「活動」裡；每個外掛都有開關，可以只允許它宣告過的主機。',
        'en-US': 'Navide plugins: a plugin can now keep its own API keys on this computer (encrypted, never synced and never returned to an agent), declare the network hosts and programs it uses, subscribe to Navide events, add items to the status bar and right-click menus, run as a pipeline node and call other plugins. The install card lists each of these before you install. Activity records every network request a plugin view makes, and a switch per plugin limits it to the hosts it declared.',
        'ja-JP': 'Navide プラグイン：プラグインは自分の API キーをこのコンピューターに保存できるようになりました（暗号化され、同期されず、エージェントに返されることもありません）。さらに、使うネットワークホストやプログラムの宣言、Navide のイベントの購読、ステータスバーや右クリックメニューへの項目追加、パイプラインのノードとしての実行、ほかのプラグインの呼び出しができます。インストール前のカードにはそれぞれが一覧表示されます。プラグインのビューが行うネットワーク要求はすべて「アクティビティ」に記録され、プラグインごとのスイッチで宣言済みのホストだけに制限できます。',
        'zh-CN': 'Navide 插件：插件现在可以把自己的 API 密钥存在这台电脑上（加密保存、不同步、不会返回给 Agent），声明会用到的网络主机和程序，订阅 Navide 事件，在状态栏和右键菜单添加项目，作为 Pipeline 节点运行，也能相互调用。安装前的说明卡会逐项列出。插件界面发出的每个网络请求都记录在“活动”里；每个插件都有开关，可以只允许它声明过的主机。',
        'ko-KR': 'Navide 플러그인: 이제 플러그인은 자신의 API 키를 이 컴퓨터에 보관할 수 있고(암호화되며 동기화되지 않고 에이전트에게 반환되지 않음), 사용하는 네트워크 호스트와 프로그램을 선언하고, Navide 이벤트를 구독하고, 상태 표시줄과 오른쪽 클릭 메뉴에 항목을 추가하고, 파이프라인 노드로 실행되고, 다른 플러그인을 호출할 수 있습니다. 설치 전 카드에 각각이 표시됩니다. 플러그인 화면이 보내는 모든 네트워크 요청은 활동에 기록되며, 플러그인별 스위치로 선언한 호스트만 허용할 수 있습니다.',
        'es-ES': 'Complementos de Navide: un complemento ahora puede guardar sus propias claves de API en este ordenador (cifradas, nunca sincronizadas y nunca devueltas a un agente), declarar los hosts de red y los programas que usa, suscribirse a eventos de Navide, añadir elementos a la barra de estado y a los menús contextuales, funcionar como nodo de pipeline y llamar a otros complementos. La tarjeta de instalación enumera cada uno antes de instalar. Actividad registra cada petición de red que hace la vista de un complemento, y un interruptor por complemento la limita a los hosts declarados.',
        'fr-FR': 'Plugins Navide : un plugin peut désormais garder ses propres clés API sur cet ordinateur (chiffrées, jamais synchronisées et jamais renvoyées à un agent), déclarer les hôtes réseau et les programmes qu’il utilise, s’abonner aux événements de Navide, ajouter des éléments à la barre d’état et aux menus contextuels, servir de nœud de pipeline et appeler d’autres plugins. La carte d’installation liste chacun de ces points avant l’installation. Activité enregistre chaque requête réseau d’une vue de plugin, et un interrupteur par plugin la limite aux hôtes déclarés.',
        'de-DE': 'Navide-Plug-ins: Ein Plug-in kann jetzt eigene API-Schlüssel auf diesem Computer ablegen (verschlüsselt, nie synchronisiert und nie an einen Agenten zurückgegeben), die genutzten Netzwerk-Hosts und Programme deklarieren, Navide-Ereignisse abonnieren, Einträge in Statusleiste und Kontextmenüs ergänzen, als Pipeline-Knoten laufen und andere Plug-ins aufrufen. Die Installationskarte listet all das vor der Installation auf. Aktivität verzeichnet jede Netzwerkanfrage einer Plug-in-Ansicht, und ein Schalter pro Plug-in beschränkt sie auf die deklarierten Hosts.',
        'pt-BR': 'Plug-ins do Navide: um plug-in agora pode guardar as próprias chaves de API neste computador (criptografadas, nunca sincronizadas e nunca devolvidas a um agente), declarar os hosts de rede e os programas que usa, assinar eventos do Navide, adicionar itens à barra de status e aos menus de clique direito, rodar como nó de pipeline e chamar outros plug-ins. O cartão de instalação lista cada item antes de instalar. Atividade registra cada requisição de rede de uma view de plug-in, e uma chave por plug-in a limita aos hosts declarados.',
        'ru-RU': 'Плагины Navide: плагин теперь может хранить собственные API-ключи на этом компьютере (в зашифрованном виде, без синхронизации и без передачи агенту), объявлять используемые сетевые хосты и программы, подписываться на события Navide, добавлять пункты в строку состояния и контекстные меню, работать как узел пайплайна и вызывать другие плагины. Карточка установки перечисляет всё это до установки. «Активность» фиксирует каждый сетевой запрос представления плагина, а переключатель для каждого плагина ограничивает его объявленными хостами.',
        'vi-VN': 'Plugin Navide: plugin nay có thể lưu khóa API của riêng nó trên máy tính này (được mã hóa, không bao giờ đồng bộ và không bao giờ trả về cho agent), khai báo máy chủ mạng và chương trình nó dùng, đăng ký sự kiện của Navide, thêm mục vào thanh trạng thái và menu chuột phải, chạy như một nút pipeline và gọi plugin khác. Thẻ cài đặt liệt kê từng mục trước khi bạn cài. Hoạt động ghi lại mọi yêu cầu mạng của giao diện plugin, và mỗi plugin có công tắc để chỉ cho phép các máy chủ đã khai báo.',
      },
      {
        'zh-TW': 'Token 面板：Tokens 分頁多了「日／週」切換和兩個新檢視。「依模型」顯示這個工作區每個模型的 token 和花費；「依帳號額度」顯示每個帳號的額度用量、每週重置時間和 7 天趨勢。Agent 用 `cli_token_stats` 加 `cost_by` 也能取得同樣的花費。沒有價格的模型顯示「—」，不會算成零。',
        'en-US': 'Token panel: the Tokens tab has a Day / Week switch and two new views. By model shows this workspace’s tokens and dollars per model; By account quota shows each account’s quota use, its weekly reset and a 7-day trend. Agents get the same costs from `cli_token_stats` with `cost_by`. A model without a price shows a dash, not zero.',
        'ja-JP': 'トークンパネル：「トークン」タブに日／週の切り替えと 2 つの新しいビューが加わりました。「モデル別」は、このワークスペースのモデルごとのトークン数と金額を表示し、「アカウントのクォータ別」は、各アカウントのクォータ使用量、週次のリセット時刻、7 日間の推移を表示します。エージェントは `cli_token_stats` に `cost_by` を付けると同じ費用を取得できます。価格のないモデルはゼロではなく「—」と表示されます。',
        'zh-CN': 'Token 面板：Tokens 标签页新增“日/周”切换和两个新视图。“按模型”显示这个工作区每个模型的 token 和费用；“按账号额度”显示每个账号的额度用量、每周重置时间和 7 天趋势。Agent 用 `cli_token_stats` 加 `cost_by` 也能获取同样的费用。没有价格的模型显示“—”，不会算作零。',
        'ko-KR': '토큰 패널: Token 탭에 일/주 전환과 새 보기 두 가지가 생겼습니다. 모델별은 이 워크스페이스의 모델별 토큰과 금액을, 계정 할당량별은 각 계정의 할당량 사용, 주간 초기화 시각, 7일 추이를 보여 줍니다. 에이전트는 `cli_token_stats`에 `cost_by`를 붙여 같은 비용을 받을 수 있습니다. 가격이 없는 모델은 0이 아니라 대시로 표시됩니다.',
        'es-ES': 'Panel de tokens: la pestaña Tokens tiene un selector Día / Semana y dos vistas nuevas. Por modelo muestra los tokens y dólares de este espacio de trabajo por modelo; Por cuota de cuenta muestra el uso de cuota de cada cuenta, su reinicio semanal y la tendencia de 7 días. Los agentes obtienen los mismos costes con `cli_token_stats` y `cost_by`. Un modelo sin precio muestra un guion, no cero.',
        'fr-FR': 'Panneau des tokens : l’onglet Tokens a un sélecteur Jour / Semaine et deux nouvelles vues. Par modèle montre les tokens et les dollars de cet espace de travail par modèle ; Par quota de compte montre l’usage du quota de chaque compte, sa réinitialisation hebdomadaire et la tendance sur 7 jours. Les agents obtiennent les mêmes coûts avec `cli_token_stats` et `cost_by`. Un modèle sans prix affiche un tiret, pas zéro.',
        'de-DE': 'Token-Panel: Der Tab Tokens hat einen Tag/Woche-Schalter und zwei neue Ansichten. Nach Modell zeigt Tokens und Dollar dieses Arbeitsbereichs pro Modell; Nach Kontokontingent zeigt die Kontingentnutzung jedes Kontos, die wöchentliche Zurücksetzung und den Verlauf über 7 Tage. Agenten erhalten dieselben Kosten über `cli_token_stats` mit `cost_by`. Ein Modell ohne Preis zeigt einen Strich, nicht null.',
        'pt-BR': 'Painel de tokens: a aba Tokens tem um seletor Dia / Semana e duas visões novas. Por modelo mostra os tokens e dólares deste ambiente de trabalho por modelo; Por cota da conta mostra o uso da cota de cada conta, o reinício semanal e a tendência de 7 dias. Os agentes obtêm os mesmos custos com `cli_token_stats` e `cost_by`. Um modelo sem preço mostra um traço, não zero.',
        'ru-RU': 'Панель токенов: на вкладке «Токены» появились переключатель «День / Неделя» и два новых вида. «По моделям» показывает токены и доллары этой рабочей области для каждой модели; «По квоте аккаунта» показывает расход квоты каждого аккаунта, его недельный сброс и динамику за 7 дней. Агенты получают те же расходы через `cli_token_stats` с `cost_by`. Модель без цены показывается прочерком, а не нулём.',
        'vi-VN': 'Bảng token: thẻ Token có công tắc Ngày / Tuần và hai chế độ xem mới. Theo mô hình hiển thị token và số tiền của không gian làm việc này cho từng mô hình; Theo hạn mức tài khoản hiển thị mức dùng hạn mức của từng tài khoản, thời điểm đặt lại hằng tuần và xu hướng 7 ngày. Agent lấy cùng chi phí qua `cli_token_stats` với `cost_by`. Mô hình chưa có giá hiển thị dấu gạch, không phải số không.',
      },
      {
        'zh-TW': 'Agent 與聊天室：OpenClaw、Hermes Agent 和 Devin 加入 ＋ 選單，選單也分成 CLI 和 Agent 兩區；這三者尚未在裝有它們的電腦上實測。Agent 可以透過 17 個新的 `channels_*` 工具操作聊天室：讀取直接回應，新增機器人、核准配對和多數綁定則要等你在「設定 → 聊天室」決定。機器人有 6 個以上時，「設定 → 聊天室」會出現搜尋框，每個機器人也會顯示狀態標記。',
        'en-US': 'Agents and Channels: OpenClaw, Hermes Agent and Devin are in the ＋ menu, now split into CLI and Agents; none of the three was tested on a machine that has it installed. Agents can work with Channels through 17 new `channels_*` tools: reads answer directly, while adding a bot, approving a pairing and most binds wait for your decision in Settings → Channels. With six or more bots, Settings → Channels has a search box and a status badge on each bot.',
        'ja-JP': 'エージェントとチャット連携：OpenClaw、Hermes Agent、Devin が ＋ メニューに加わり、メニューは CLI とエージェントの 2 つに分かれました。この 3 つは、インストール済みのマシンではまだ検証していません。エージェントは 17 個の新しい `channels_*` ツールでチャット連携を扱えます。読み取りはそのまま答えますが、ボットの追加、ペアリングの承認、ほとんどの紐づけは「設定 → チャット連携」であなたが決めるまで待ちます。ボットが 6 個以上あると、「設定 → チャット連携」に検索ボックスが表示され、各ボットに状態バッジが付きます。',
        'zh-CN': 'Agent 与聊天室：OpenClaw、Hermes Agent 和 Devin 加入 ＋ 菜单，菜单也分为 CLI 和 Agent 两区；这三者尚未在装有它们的电脑上实测。Agent 可以通过 17 个新的 `channels_*` 工具操作聊天室：读取直接响应，添加机器人、批准配对和多数绑定则要等你在“设置 → 聊天室”决定。机器人有 6 个以上时，“设置 → 聊天室”会出现搜索框，每个机器人也会显示状态标记。',
        'ko-KR': '에이전트와 채널: OpenClaw, Hermes Agent, Devin이 ＋ 메뉴에 추가되었고 메뉴는 CLI와 Agent로 나뉩니다. 세 가지 모두 설치된 컴퓨터에서 아직 검증하지 않았습니다. 에이전트는 새 `channels_*` 도구 17개로 채널을 다룰 수 있습니다. 읽기는 바로 응답하지만, 봇 추가, 페어링 승인, 대부분의 연결은 설정 → 채널에서 사용자가 결정할 때까지 기다립니다. 봇이 6개 이상이면 설정 → 채널에 검색 상자가 나타나고 각 봇에 상태 배지가 붙습니다.',
        'es-ES': 'Agentes y Channels: OpenClaw, Hermes Agent y Devin están en el menú ＋, ahora dividido en CLI y Agentes; ninguno de los tres se ha probado en un equipo que lo tenga instalado. Los agentes pueden trabajar con Channels mediante 17 herramientas `channels_*` nuevas: las lecturas responden al momento, mientras que añadir un bot, aprobar un emparejamiento y la mayoría de las vinculaciones esperan tu decisión en Ajustes → Channels. Con seis bots o más, Ajustes → Channels tiene un cuadro de búsqueda y una insignia de estado en cada bot.',
        'fr-FR': 'Agents et canaux : OpenClaw, Hermes Agent et Devin sont dans le menu ＋, désormais séparé en CLI et Agents ; aucun des trois n’a été testé sur une machine où il est installé. Les agents peuvent gérer les canaux avec 17 nouveaux outils `channels_*` : les lectures répondent directement, tandis qu’ajouter un bot, approuver un appairage et la plupart des liaisons attendent votre décision dans Réglages → Canaux. À partir de six bots, Réglages → Canaux propose une zone de recherche et un badge d’état sur chaque bot.',
        'de-DE': 'Agenten und Kanäle: OpenClaw, Hermes Agent und Devin stehen im ＋-Menü, das jetzt in CLI und Agenten geteilt ist; keiner der drei wurde auf einem Rechner getestet, auf dem er installiert ist. Agenten können Kanäle über 17 neue `channels_*`-Werkzeuge bedienen: Lesezugriffe antworten direkt, während das Hinzufügen eines Bots, das Genehmigen einer Kopplung und die meisten Verknüpfungen auf deine Entscheidung unter Einstellungen → Kanäle warten. Ab sechs Bots hat Einstellungen → Kanäle ein Suchfeld und an jedem Bot ein Status-Abzeichen.',
        'pt-BR': 'Agentes e canais: OpenClaw, Hermes Agent e Devin estão no menu ＋, agora dividido em CLI e Agentes; nenhum dos três foi testado num computador que o tenha instalado. Os agentes podem trabalhar com canais por meio de 17 novas ferramentas `channels_*`: leituras respondem na hora, enquanto adicionar um bot, aprovar um pareamento e a maioria das vinculações esperam sua decisão em Configurações → Canais. Com seis bots ou mais, Configurações → Canais ganha uma caixa de busca e um selo de status em cada bot.',
        'ru-RU': 'Агенты и каналы: OpenClaw, Hermes Agent и Devin появились в меню ＋, которое теперь разделено на CLI и агентов; ни один из трёх не проверялся на компьютере, где он установлен. Агенты могут работать с каналами через 17 новых инструментов `channels_*`: чтение отвечает сразу, а добавление бота, одобрение сопряжения и большинство привязок ждут вашего решения в разделе «Настройки → Каналы». Если ботов шесть или больше, в разделе «Настройки → Каналы» появляется поле поиска, а у каждого бота — значок состояния.',
        'vi-VN': 'Agent và kênh: OpenClaw, Hermes Agent và Devin có trong menu ＋, nay chia thành CLI và Agent; cả ba chưa được kiểm thử trên máy đã cài chúng. Agent có thể làm việc với kênh qua 17 công cụ `channels_*` mới: thao tác đọc trả lời ngay, còn thêm bot, phê duyệt ghép nối và phần lớn thao tác liên kết phải chờ bạn quyết định trong Cài đặt → Kênh. Khi có từ sáu bot trở lên, Cài đặt → Kênh có ô tìm kiếm và mỗi bot có huy hiệu trạng thái.',
      },
      {
        'zh-TW': '終端機分格：`cli_send` 和 `cli_open_agent` 支援 `submit: false`，會把指令填到 shell 的命令列但不按 Enter，由你檢查後自己執行。只讀取公鑰（例如 `~/.ssh/id_ed25519.pub`）不再被當成碰觸憑證；私鑰仍受保護。',
        'en-US': 'Terminal panes: `cli_send` and `cli_open_agent` take `submit: false`, which puts a command on the shell’s command line without pressing Enter, so you check it and run it yourself. Only reading a public key such as `~/.ssh/id_ed25519.pub` no longer counts as touching a credential; private keys are still protected.',
        'ja-JP': 'ターミナルペイン：`cli_send` と `cli_open_agent` が `submit: false` に対応しました。コマンドをシェルのコマンドラインに入れるだけで Enter は押さないので、内容を確認してから自分で実行できます。`~/.ssh/id_ed25519.pub` のような公開鍵を読むだけなら、認証情報に触れたとは見なされなくなりました。秘密鍵は引き続き保護されます。',
        'zh-CN': '终端分格：`cli_send` 和 `cli_open_agent` 支持 `submit: false`，会把命令填到 shell 的命令行但不按 Enter，由你检查后自己运行。只读取公钥（例如 `~/.ssh/id_ed25519.pub`）不再被视为触碰凭据；私钥仍受保护。',
        'ko-KR': '터미널 패널: `cli_send`와 `cli_open_agent`가 `submit: false`를 받습니다. 명령을 셸의 명령줄에 넣기만 하고 Enter는 누르지 않으므로, 직접 확인하고 실행하면 됩니다. `~/.ssh/id_ed25519.pub` 같은 공개 키를 읽기만 하는 것은 더 이상 자격 증명을 건드린 것으로 보지 않으며, 개인 키는 계속 보호됩니다.',
        'es-ES': 'Paneles de terminal: `cli_send` y `cli_open_agent` aceptan `submit: false`, que deja un comando en la línea de órdenes del shell sin pulsar Intro, para que lo revises y lo ejecutes tú. Solo leer una clave pública como `~/.ssh/id_ed25519.pub` ya no cuenta como tocar una credencial; las claves privadas siguen protegidas.',
        'fr-FR': 'Panneaux de terminal : `cli_send` et `cli_open_agent` acceptent `submit: false`, qui place une commande sur la ligne de commande du shell sans appuyer sur Entrée, pour que vous la vérifiiez et la lanciez vous-même. Lire seulement une clé publique comme `~/.ssh/id_ed25519.pub` ne compte plus comme toucher un identifiant ; les clés privées restent protégées.',
        'de-DE': 'Terminal-Bereiche: `cli_send` und `cli_open_agent` nehmen `submit: false` an, das einen Befehl in die Befehlszeile der Shell setzt, ohne Enter zu drücken, damit du ihn prüfst und selbst ausführst. Das bloße Lesen eines öffentlichen Schlüssels wie `~/.ssh/id_ed25519.pub` gilt nicht mehr als Zugriff auf Zugangsdaten; private Schlüssel bleiben geschützt.',
        'pt-BR': 'Painéis de terminal: `cli_send` e `cli_open_agent` aceitam `submit: false`, que coloca um comando na linha de comando do shell sem apertar Enter, para você conferir e executar. Apenas ler uma chave pública como `~/.ssh/id_ed25519.pub` não conta mais como mexer em uma credencial; as chaves privadas continuam protegidas.',
        'ru-RU': 'Панели терминала: `cli_send` и `cli_open_agent` принимают `submit: false`, который помещает команду в командную строку оболочки без нажатия Enter, чтобы вы проверили и запустили её сами. Простое чтение открытого ключа, например `~/.ssh/id_ed25519.pub`, больше не считается обращением к учётным данным; закрытые ключи по-прежнему защищены.',
        'vi-VN': 'Khung terminal: `cli_send` và `cli_open_agent` nhận `submit: false`, đặt lệnh lên dòng lệnh của shell mà không nhấn Enter, để bạn kiểm tra rồi tự chạy. Chỉ đọc khóa công khai như `~/.ssh/id_ed25519.pub` không còn bị coi là chạm vào thông tin xác thực; khóa riêng vẫn được bảo vệ.',
      },
      {
        'zh-TW': 'Navide Marketplace 搬到 marketplace.navide.dev，發佈與開發者後台搬到 developers.navide.dev。App 連線的 Registry 位址不變，已安裝的外掛簽章照常有效。外掛開發者在 App 和開發者網站都有一份入門步驟清單。',
        'en-US': 'Navide Marketplace moved to marketplace.navide.dev, and publishing and the developer dashboard to developers.navide.dev. The App talks to the same Registry address as before, and installed plugins keep their signatures. Plugin developers get a getting-started checklist in the App and on the developer site.',
        'ja-JP': 'Navide マーケットプレイスは marketplace.navide.dev に、公開と開発者ダッシュボードは developers.navide.dev に移転しました。App が接続する Registry のアドレスは変わらず、インストール済みプラグインの署名もそのまま有効です。プラグイン開発者向けに、App と開発者サイトの両方に入門手順のチェックリストを用意しました。',
        'zh-CN': 'Navide Marketplace 迁移到 marketplace.navide.dev，发布与开发者后台迁移到 developers.navide.dev。App 连接的 Registry 地址不变，已安装插件的签名照常有效。插件开发者在 App 和开发者网站都有一份入门步骤清单。',
        'ko-KR': 'Navide Marketplace는 marketplace.navide.dev로, 게시와 개발자 대시보드는 developers.navide.dev로 옮겼습니다. 앱은 이전과 같은 Registry 주소에 연결하며, 설치된 플러그인의 서명도 그대로 유효합니다. 플러그인 개발자는 앱과 개발자 사이트에서 시작 단계 체크리스트를 볼 수 있습니다.',
        'es-ES': 'Navide Marketplace se mudó a marketplace.navide.dev, y la publicación y el panel de desarrolladores a developers.navide.dev. La aplicación sigue usando la misma dirección del Registry, y los complementos instalados conservan sus firmas. Los desarrolladores de complementos tienen una lista de primeros pasos en la aplicación y en el sitio para desarrolladores.',
        'fr-FR': 'Navide Marketplace a déménagé sur marketplace.navide.dev, et la publication ainsi que le tableau de bord développeur sur developers.navide.dev. L’application utilise la même adresse de Registry qu’avant, et les plugins installés gardent leurs signatures. Les développeurs de plugins disposent d’une liste de premiers pas dans l’application et sur le site développeur.',
        'de-DE': 'Navide Marketplace ist nach marketplace.navide.dev umgezogen, Veröffentlichen und das Entwickler-Dashboard nach developers.navide.dev. Die App nutzt dieselbe Registry-Adresse wie zuvor, und installierte Plug-ins behalten ihre Signaturen. Plug-in-Entwickler finden eine Checkliste für den Einstieg in der App und auf der Entwicklerseite.',
        'pt-BR': 'O Navide Marketplace mudou para marketplace.navide.dev, e a publicação e o painel do desenvolvedor para developers.navide.dev. O app usa o mesmo endereço do Registry de antes, e os plug-ins instalados mantêm suas assinaturas. Desenvolvedores de plug-ins ganham uma lista de primeiros passos no app e no site de desenvolvedores.',
        'ru-RU': 'Navide Marketplace переехал на marketplace.navide.dev, а публикация и панель разработчика — на developers.navide.dev. Приложение обращается к тому же адресу Registry, что и раньше, и установленные плагины сохраняют подписи. Разработчики плагинов получают список первых шагов в приложении и на сайте для разработчиков.',
        'vi-VN': 'Navide Marketplace đã chuyển sang marketplace.navide.dev, còn phát hành và bảng điều khiển nhà phát triển chuyển sang developers.navide.dev. Ứng dụng vẫn dùng cùng địa chỉ Registry như trước, và plugin đã cài vẫn giữ chữ ký. Nhà phát triển plugin có danh sách các bước bắt đầu trong ứng dụng và trên trang dành cho nhà phát triển.',
      },
      {
        'zh-TW': '修正：連續執行好幾天的 Navide，後端檔案不會再被系統的暫存清理刪掉（之前會讓新的 MCP 工作階段一直失敗，直到重新啟動）。CPU 全滿時 Pipeline 也能可靠開跑；資料夾中文名稱字數相同的兩個工作區，不會再互相算到對方的 Claude 用量；中文介面一律把 pane 稱為「分格」。',
        'en-US': 'Fixes: a Navide left running for days no longer loses parts of its backend to the system’s temp cleaner, which had made every new MCP session fail until a restart. Pipelines start reliably on a fully busy computer, two workspaces whose Chinese folder names have the same length no longer count each other’s Claude usage, and the Chinese interface calls a pane 分格 everywhere.',
        'ja-JP': '修正：何日も動かしている Navide で、バックエンドのファイルがシステムの一時ファイル掃除に消されることはなくなりました（以前は再起動するまで新しい MCP セッションがすべて失敗していました）。CPU が埋まっていてもパイプラインが確実に始まり、中国語のフォルダー名の文字数が同じ 2 つのワークスペースが互いの Claude の使用量を数えることもなくなりました。中国語の画面では、ペインを一貫して「分格」と呼びます。',
        'zh-CN': '修复：连续运行好几天的 Navide，后端文件不会再被系统的临时文件清理删掉（之前会让新的 MCP 会话一直失败，直到重新启动）。CPU 全满时 Pipeline 也能可靠启动；文件夹中文名称字数相同的两个工作区，不会再互相算到对方的 Claude 用量；中文界面一律把 pane 称为“分格”。',
        'ko-KR': '수정: 며칠씩 켜 둔 Navide에서 백엔드 파일 일부가 시스템의 임시 파일 정리로 지워지는 일이 없어졌습니다(이전에는 다시 시작할 때까지 새 MCP 세션이 모두 실패했습니다). CPU가 꽉 찬 컴퓨터에서도 파이프라인이 안정적으로 시작되고, 중국어 폴더 이름의 글자 수가 같은 두 워크스페이스가 서로의 Claude 사용량을 세지 않으며, 중국어 화면은 패널을 모두 「分格」로 부릅니다.',
        'es-ES': 'Correcciones: un Navide que lleva días abierto ya no pierde partes de su backend por el limpiador de temporales del sistema, que hacía fallar cada nueva sesión MCP hasta reiniciar. Los pipelines arrancan con fiabilidad en un equipo totalmente ocupado, dos espacios de trabajo cuyas carpetas tienen nombres chinos de la misma longitud ya no cuentan el uso de Claude del otro, y la interfaz en chino llama 分格 al panel en todas partes.',
        'fr-FR': 'Corrections : un Navide ouvert depuis des jours ne perd plus de morceaux de son backend à cause du nettoyage des fichiers temporaires du système, qui faisait échouer toute nouvelle session MCP jusqu’au redémarrage. Les pipelines démarrent de façon fiable sur un ordinateur saturé, deux espaces de travail dont les dossiers ont des noms chinois de même longueur ne comptent plus l’usage Claude de l’autre, et l’interface chinoise appelle partout un panneau 分格.',
        'de-DE': 'Korrekturen: Ein seit Tagen laufendes Navide verliert keine Teile seines Backends mehr an die Temp-Bereinigung des Systems, die bis zum Neustart jede neue MCP-Sitzung scheitern ließ. Pipelines starten zuverlässig auf einem voll ausgelasteten Rechner, zwei Arbeitsbereiche, deren chinesische Ordnernamen gleich lang sind, zählen nicht mehr gegenseitig ihre Claude-Nutzung, und die chinesische Oberfläche nennt einen Bereich überall 分格.',
        'pt-BR': 'Correções: um Navide aberto há dias não perde mais partes do backend para a limpeza de temporários do sistema, que fazia toda nova sessão MCP falhar até reiniciar. Os pipelines iniciam de forma confiável num computador totalmente ocupado, dois ambientes de trabalho cujas pastas têm nomes chineses do mesmo tamanho não contam mais o uso de Claude um do outro, e a interface em chinês chama o painel de 分格 em todo lugar.',
        'ru-RU': 'Исправления: Navide, работающий несколько дней, больше не теряет части бэкенда из-за системной очистки временных файлов, из-за которой каждый новый сеанс MCP не запускался до перезапуска. Пайплайны надёжно стартуют на полностью загруженном компьютере, две рабочие области с китайскими именами папок одинаковой длины больше не считают чужое использование Claude, а китайский интерфейс везде называет панель 分格.',
        'vi-VN': 'Sửa lỗi: Navide chạy nhiều ngày không còn bị trình dọn tệp tạm của hệ thống xóa mất một phần backend, điều từng khiến mọi phiên MCP mới thất bại cho đến khi khởi động lại. Pipeline khởi chạy ổn định trên máy bận hết CPU, hai không gian làm việc có tên thư mục tiếng Trung cùng độ dài không còn đếm lượng dùng Claude của nhau, và giao diện tiếng Trung thống nhất gọi khung là 分格.',
      },
    ],
  },
  {
    version: '0.2.38',
    title: {
      'zh-TW': 'Agent 讀網頁更省 token、Git 程序大幅減少，Telegram 回覆更快',
      'en-US': 'Lighter Browser Snapshots for Agents, Far Fewer Git Processes and Faster Telegram Replies',
      'ja-JP': 'エージェントのページ読み取りがより軽く、Git プロセスが大幅に減り、Telegram の返信がより速く',
      'zh-CN': 'Agent 读网页更省 token、Git 进程大幅减少，Telegram 回复更快',
      'ko-KR': '에이전트의 더 가벼운 브라우저 스냅샷, 크게 줄어든 Git 프로세스, 더 빠른 Telegram 답장',
      'es-ES': 'Instantáneas del navegador más ligeras para los agentes, muchos menos procesos de Git y respuestas de Telegram más rápidas',
      'fr-FR': 'Des instantanés de navigateur plus légers pour les agents, bien moins de processus Git et des réponses Telegram plus rapides',
      'de-DE': 'Schlankere Browser-Snapshots für Agenten, weit weniger Git-Prozesse und schnellere Telegram-Antworten',
      'pt-BR': 'Snapshots do navegador mais leves para agentes, muito menos processos do Git e respostas do Telegram mais rápidas',
      'ru-RU': 'Более лёгкие снимки страниц для агентов, гораздо меньше процессов Git и более быстрые ответы в Telegram',
      'vi-VN': 'Ảnh chụp trang nhẹ hơn cho agent, ít tiến trình Git hơn hẳn và trả lời Telegram nhanh hơn',
    },
    highlights: [
      {
        'zh-TW': 'Navide Browser：`browser_snapshot` 加上 `filter: "interactive"` 只列出控制項、標題和頁面區塊，`root` 可以只展開某一個元素。`browser_act` 加上 `diff: true` 只回傳動作後有變化的部分。在 Wikipedia、MDN、GitHub 和 Hacker News 上，快照小了 65–87%。不用這些新選項時，回應和以前完全相同。Navide Browser 1.1.0。',
        'en-US': 'Navide Browser: `browser_snapshot` with `filter: "interactive"` lists only controls, headings and landmarks, and `root` expands a single element. `browser_act` with `diff: true` returns only what changed after the action. On Wikipedia, MDN, GitHub and Hacker News, snapshots shrank by 65–87%. Without the new options every answer is the same as before. Navide Browser 1.1.0.',
        'ja-JP': 'Navide Browser：`browser_snapshot` に `filter: "interactive"` を付けると、操作できる要素、見出し、ランドマークだけを一覧にし、`root` で 1 つの要素だけを展開できます。`browser_act` に `diff: true` を付けると、操作後に変わった部分だけを返します。Wikipedia、MDN、GitHub、Hacker News では、スナップショットが 65～87% 小さくなりました。新しいオプションを使わなければ、応答は以前とまったく同じです。Navide Browser 1.1.0。',
        'zh-CN': 'Navide Browser：`browser_snapshot` 加上 `filter: "interactive"` 只列出控件、标题和页面区块，`root` 可以只展开某一个元素。`browser_act` 加上 `diff: true` 只返回操作后有变化的部分。在 Wikipedia、MDN、GitHub 和 Hacker News 上，快照小了 65–87%。不用这些新选项时，响应和以前完全相同。Navide Browser 1.1.0。',
        'ko-KR': 'Navide Browser: `browser_snapshot`에 `filter: "interactive"`를 주면 컨트롤, 제목, 랜드마크만 나열하고, `root`로 요소 하나만 펼칠 수 있습니다. `browser_act`에 `diff: true`를 주면 동작 후 바뀐 부분만 돌려줍니다. Wikipedia, MDN, GitHub, Hacker News에서 스냅샷이 65–87% 줄었습니다. 새 옵션을 쓰지 않으면 모든 응답은 이전과 같습니다. Navide Browser 1.1.0.',
        'es-ES': 'Navide Browser: `browser_snapshot` con `filter: "interactive"` lista solo controles, encabezados y regiones, y `root` expande un solo elemento. `browser_act` con `diff: true` devuelve solo lo que cambió tras la acción. En Wikipedia, MDN, GitHub y Hacker News, las instantáneas se redujeron entre un 65 y un 87 %. Sin las opciones nuevas, todas las respuestas son iguales que antes. Navide Browser 1.1.0.',
        'fr-FR': 'Navide Browser : `browser_snapshot` avec `filter: "interactive"` ne liste que les contrôles, les titres et les repères, et `root` déplie un seul élément. `browser_act` avec `diff: true` ne renvoie que ce qui a changé après l’action. Sur Wikipedia, MDN, GitHub et Hacker News, les instantanés ont diminué de 65 à 87 %. Sans les nouvelles options, chaque réponse est identique à avant. Navide Browser 1.1.0.',
        'de-DE': 'Navide Browser: `browser_snapshot` mit `filter: "interactive"` listet nur Bedienelemente, Überschriften und Landmarks, und `root` klappt ein einzelnes Element auf. `browser_act` mit `diff: true` liefert nur, was sich nach der Aktion geändert hat. Auf Wikipedia, MDN, GitHub und Hacker News wurden Snapshots um 65–87 % kleiner. Ohne die neuen Optionen ist jede Antwort wie bisher. Navide Browser 1.1.0.',
        'pt-BR': 'Navide Browser: `browser_snapshot` com `filter: "interactive"` lista só controles, títulos e regiões, e `root` expande um único elemento. `browser_act` com `diff: true` devolve só o que mudou após a ação. Na Wikipedia, MDN, GitHub e Hacker News, os snapshots encolheram de 65 a 87%. Sem as novas opções, toda resposta é igual a antes. Navide Browser 1.1.0.',
        'ru-RU': 'Navide Browser: `browser_snapshot` с `filter: "interactive"` перечисляет только элементы управления, заголовки и ориентиры, а `root` раскрывает один элемент. `browser_act` с `diff: true` возвращает только то, что изменилось после действия. На Wikipedia, MDN, GitHub и Hacker News снимки уменьшились на 65–87 %. Без новых параметров все ответы такие же, как раньше. Navide Browser 1.1.0.',
        'vi-VN': 'Navide Browser: `browser_snapshot` với `filter: "interactive"` chỉ liệt kê các điều khiển, tiêu đề và vùng mốc, còn `root` mở rộng một phần tử duy nhất. `browser_act` với `diff: true` chỉ trả về phần thay đổi sau thao tác. Trên Wikipedia, MDN, GitHub và Hacker News, ảnh chụp nhỏ đi 65–87%. Không dùng các tùy chọn mới thì mọi câu trả lời vẫn như trước. Navide Browser 1.1.0.',
      },
      {
        'zh-TW': 'Git：工作區設在家目錄時，不會再引發一大串 git 程序。在 Windows 上，不是 repository 的資料夾不會再讓 Navide 每分鐘跑約 1,000 個 git 程序；Navide 監看 repository 時，git 指令也不會再讓系統記憶體一直增加。舊版已經吃掉的記憶體要重新啟動 Windows 才會釋放。',
        'en-US': 'Git: a workspace set to your home folder no longer sets off a storm of git processes. On Windows, a folder that is not a repository no longer makes Navide run about 1,000 git processes a minute, and git commands no longer make the system’s memory grow while Navide watches a repository. Memory an earlier version already took is released only when Windows restarts.',
        'ja-JP': 'Git：ワークスペースをホームフォルダーにしても、大量の git プロセスが起動しなくなりました。Windows では、リポジトリではないフォルダーで Navide が毎分約 1,000 個の git プロセスを動かすことはなくなり、Navide がリポジトリを監視している間に git コマンドでシステムのメモリが増え続けることもなくなりました。以前のバージョンですでに使われたメモリは、Windows を再起動するまで解放されません。',
        'zh-CN': 'Git：工作区设在主目录时，不会再引发一大串 git 进程。在 Windows 上，不是 repository 的文件夹不会再让 Navide 每分钟运行约 1,000 个 git 进程；Navide 监视 repository 时，git 命令也不会再让系统内存持续增加。旧版已经占用的内存要重启 Windows 才会释放。',
        'ko-KR': 'Git: 워크스페이스를 홈 폴더로 지정해도 git 프로세스가 폭주하지 않습니다. Windows에서 저장소가 아닌 폴더 때문에 Navide가 분당 약 1,000개의 git 프로세스를 실행하는 일이 없어졌고, Navide가 저장소를 지켜보는 동안 git 명령 때문에 시스템 메모리가 계속 늘지도 않습니다. 이전 버전이 이미 차지한 메모리는 Windows를 다시 시작해야 해제됩니다.',
        'es-ES': 'Git: un espacio de trabajo en tu carpeta personal ya no desata una avalancha de procesos de git. En Windows, una carpeta que no es un repositorio ya no hace que Navide ejecute unos 1.000 procesos de git por minuto, y los comandos de git ya no hacen crecer la memoria del sistema mientras Navide vigila un repositorio. La memoria que una versión anterior ya ocupó solo se libera al reiniciar Windows.',
        'fr-FR': 'Git : un espace de travail placé sur votre dossier personnel ne déclenche plus une avalanche de processus git. Sous Windows, un dossier qui n’est pas un dépôt ne fait plus lancer à Navide environ 1 000 processus git par minute, et les commandes git ne font plus grossir la mémoire du système pendant que Navide surveille un dépôt. La mémoire déjà prise par une version précédente n’est libérée qu’au redémarrage de Windows.',
        'de-DE': 'Git: Ein Arbeitsbereich im Home-Ordner löst keine Flut von Git-Prozessen mehr aus. Unter Windows lässt ein Ordner, der kein Repository ist, Navide nicht mehr etwa 1.000 Git-Prozesse pro Minute starten, und Git-Befehle lassen den Systemspeicher nicht mehr wachsen, während Navide ein Repository beobachtet. Speicher, den eine frühere Version schon belegt hat, wird erst mit einem Windows-Neustart frei.',
        'pt-BR': 'Git: um ambiente de trabalho na sua pasta pessoal não dispara mais uma enxurrada de processos do git. No Windows, uma pasta que não é repositório não faz mais o Navide rodar cerca de 1.000 processos do git por minuto, e os comandos do git não fazem mais a memória do sistema crescer enquanto o Navide observa um repositório. A memória que uma versão anterior já ocupou só é liberada ao reiniciar o Windows.',
        'ru-RU': 'Git: рабочая область в домашней папке больше не вызывает лавину процессов git. В Windows папка, которая не является репозиторием, больше не заставляет Navide запускать около 1000 процессов git в минуту, а команды git больше не увеличивают системную память, пока Navide следит за репозиторием. Память, уже занятую предыдущей версией, освобождает только перезагрузка Windows.',
        'vi-VN': 'Git: không gian làm việc đặt ở thư mục chính không còn gây ra hàng loạt tiến trình git. Trên Windows, thư mục không phải kho mã không còn khiến Navide chạy khoảng 1.000 tiến trình git mỗi phút, và lệnh git không còn làm bộ nhớ hệ thống tăng dần khi Navide theo dõi một kho mã. Bộ nhớ mà phiên bản cũ đã chiếm chỉ được giải phóng khi khởi động lại Windows.',
      },
      {
        'zh-TW': 'Telegram：Claude Code 分格的回覆會在回合結束的當下送出，不必等對話紀錄讀完；在負載重的電腦上，那一段等待曾經長達好幾分鐘，有時回覆還會遺失。喚醒一個視窗已經關掉的分格，現在會把它重新開啟。',
        'en-US': 'Telegram: a reply from a Claude Code pane is posted the moment its turn ends, instead of waiting for the conversation log to be read, which on a loaded computer took minutes and sometimes lost the reply. Waking a pane whose window had closed now opens it again.',
        'ja-JP': 'Telegram：Claude Code ペインの返信は、会話ログの読み取りを待たずに、ターンが終わった時点で送られるようになりました。負荷の高いコンピューターでは、この待ちが数分に及び、返信が失われることもありました。ウィンドウが閉じたペインを起こすと、ペインを開き直すようになりました。',
        'zh-CN': 'Telegram：Claude Code 分格的回复会在回合结束的当下发出，不必等对话记录读完；在负载重的电脑上，那段等待曾经长达好几分钟，有时回复还会丢失。唤醒一个窗口已经关闭的分格，现在会把它重新打开。',
        'ko-KR': 'Telegram: Claude Code 패널의 답장은 대화 기록을 읽을 때까지 기다리지 않고 턴이 끝나는 즉시 게시됩니다. 부하가 큰 컴퓨터에서는 이 대기가 몇 분씩 걸리고 답장이 사라지기도 했습니다. 창이 닫힌 패널을 깨우면 이제 다시 엽니다.',
        'es-ES': 'Telegram: la respuesta de un panel de Claude Code se publica en cuanto termina su turno, sin esperar a que se lea el registro de la conversación, algo que en un equipo cargado tardaba minutos y a veces perdía la respuesta. Despertar un panel cuya ventana se cerró ahora lo vuelve a abrir.',
        'fr-FR': 'Telegram : la réponse d’un panneau Claude Code est publiée dès la fin de son tour, sans attendre la lecture du journal de conversation, qui sur un ordinateur chargé prenait des minutes et perdait parfois la réponse. Réveiller un panneau dont la fenêtre a été fermée le rouvre désormais.',
        'de-DE': 'Telegram: Die Antwort eines Claude-Code-Bereichs wird gepostet, sobald sein Durchgang endet, statt auf das Lesen des Gesprächsprotokolls zu warten, was auf einem ausgelasteten Rechner Minuten dauerte und die Antwort manchmal verlor. Einen Bereich aufzuwecken, dessen Fenster geschlossen wurde, öffnet ihn jetzt wieder.',
        'pt-BR': 'Telegram: a resposta de um painel do Claude Code é publicada assim que o turno termina, sem esperar a leitura do registro da conversa, que num computador sobrecarregado levava minutos e às vezes perdia a resposta. Acordar um painel cuja janela foi fechada agora o abre de novo.',
        'ru-RU': 'Telegram: ответ панели Claude Code отправляется сразу по окончании хода, не дожидаясь чтения журнала разговора, которое на загруженном компьютере занимало минуты и иногда теряло ответ. Пробуждение панели, окно которой закрыто, теперь снова её открывает.',
        'vi-VN': 'Telegram: câu trả lời từ khung Claude Code được gửi ngay khi lượt kết thúc, thay vì chờ đọc nhật ký hội thoại, việc mà trên máy tải nặng từng mất vài phút và đôi khi làm mất câu trả lời. Đánh thức khung có cửa sổ đã đóng nay sẽ mở lại nó.',
      },
      {
        'zh-TW': 'Token：Codex 的用量不再把快取輸入和推理輸出重複計算。新的用量只算一次；更新前記下的總數不會重算，所以仍然偏高。',
        'en-US': 'Tokens: Codex usage no longer counts cached input and reasoning output twice. New usage is counted once; totals recorded before the update are not recalculated, so they stay too high.',
        'ja-JP': 'トークン：Codex の使用量で、キャッシュされた入力と推論の出力を二重に数えなくなりました。新しい使用量は 1 回だけ数えます。更新前に記録された合計は再計算されないため、高いままです。',
        'zh-CN': 'Token：Codex 的用量不再把缓存输入和推理输出重复计算。新的用量只算一次；更新前记录的总数不会重算，所以仍然偏高。',
        'ko-KR': '토큰: Codex 사용량에서 캐시된 입력과 추론 출력을 두 번 세지 않습니다. 새 사용량은 한 번만 셉니다. 업데이트 전에 기록된 합계는 다시 계산하지 않으므로 여전히 높게 나옵니다.',
        'es-ES': 'Tokens: el uso de Codex ya no cuenta dos veces la entrada en caché ni la salida de razonamiento. El uso nuevo se cuenta una vez; los totales registrados antes de la actualización no se recalculan, así que siguen siendo demasiado altos.',
        'fr-FR': 'Tokens : l’usage de Codex ne compte plus deux fois l’entrée en cache et la sortie de raisonnement. Le nouvel usage est compté une fois ; les totaux enregistrés avant la mise à jour ne sont pas recalculés et restent donc trop élevés.',
        'de-DE': 'Tokens: Die Codex-Nutzung zählt zwischengespeicherte Eingaben und Reasoning-Ausgaben nicht mehr doppelt. Neue Nutzung wird einmal gezählt; vor dem Update erfasste Summen werden nicht neu berechnet und bleiben daher zu hoch.',
        'pt-BR': 'Tokens: o uso do Codex não conta mais duas vezes a entrada em cache e a saída de raciocínio. O uso novo é contado uma vez; os totais registrados antes da atualização não são recalculados e continuam altos demais.',
        'ru-RU': 'Токены: использование Codex больше не учитывает дважды кэшированный ввод и вывод рассуждений. Новое использование считается один раз; итоги, записанные до обновления, не пересчитываются и остаются завышенными.',
        'vi-VN': 'Token: mức dùng Codex không còn tính hai lần đầu vào đã lưu đệm và đầu ra suy luận. Mức dùng mới chỉ được tính một lần; tổng đã ghi trước khi cập nhật không được tính lại nên vẫn cao hơn thực tế.',
      },
      {
        'zh-TW': '修正：在 Windows 上，使用者名稱無法用系統字碼頁表示時（例如英文版 Windows 上的中文名稱），Navide 現在能正常啟動。Agent 自己開始新回合時，STOP 標記會消失；Navide 放棄輸入的訊息不會再殘留在輸入框；任務晚幾秒才出現時，`cli_open_agent` 不會再誤報失敗。',
        'en-US': 'Fixes: on Windows, Navide now starts for a user whose name the system’s code page cannot write, such as a Chinese name on an English Windows. The STOP badge clears when the agent starts its next turn on its own, a message Navide gives up typing no longer leaves part of itself in the input box, and `cli_open_agent` no longer reports a task as failed when it showed up a few seconds late.',
        'ja-JP': '修正：Windows で、ユーザー名をシステムのコードページで表せない場合（英語版 Windows で中国語の名前など）でも Navide が起動するようになりました。エージェントが自分で次のターンを始めると STOP バッジが消え、Navide が入力をあきらめたメッセージが入力欄に残ることもなくなりました。タスクの表示が数秒遅れても、`cli_open_agent` が失敗と報告することはなくなりました。',
        'zh-CN': '修复：在 Windows 上，用户名无法用系统代码页表示时（例如英文版 Windows 上的中文名称），Navide 现在能正常启动。Agent 自己开始新回合时，STOP 标记会消失；Navide 放弃输入的消息不会再残留在输入框；任务晚几秒才出现时，`cli_open_agent` 不会再误报失败。',
        'ko-KR': '수정: Windows에서 시스템 코드 페이지로 쓸 수 없는 사용자 이름(영어판 Windows의 중국어 이름 등)이어도 Navide가 시작됩니다. 에이전트가 스스로 다음 턴을 시작하면 STOP 배지가 사라지고, Navide가 입력을 포기한 메시지가 입력란에 남지 않으며, 작업이 몇 초 늦게 나타나도 `cli_open_agent`가 실패로 보고하지 않습니다.',
        'es-ES': 'Correcciones: en Windows, Navide ahora arranca para un usuario cuyo nombre no puede escribir la página de códigos del sistema, como un nombre chino en un Windows en inglés. La insignia STOP desaparece cuando el agente empieza solo su siguiente turno, un mensaje que Navide deja de escribir ya no deja restos en el cuadro de entrada, y `cli_open_agent` ya no da por fallida una tarea que apareció unos segundos tarde.',
        'fr-FR': 'Corrections : sous Windows, Navide démarre désormais pour un utilisateur dont le nom ne s’écrit pas dans la page de codes du système, comme un nom chinois sur un Windows anglais. Le badge STOP disparaît quand l’agent commence seul son tour suivant, un message que Navide renonce à taper ne laisse plus de reste dans la zone de saisie, et `cli_open_agent` ne signale plus en échec une tâche apparue quelques secondes plus tard.',
        'de-DE': 'Korrekturen: Unter Windows startet Navide jetzt für einen Benutzer, dessen Name die Codepage des Systems nicht darstellen kann, etwa ein chinesischer Name auf einem englischen Windows. Das STOP-Abzeichen verschwindet, wenn der Agent von sich aus den nächsten Durchgang beginnt, eine Nachricht, deren Eingabe Navide aufgibt, hinterlässt keine Reste mehr im Eingabefeld, und `cli_open_agent` meldet eine Aufgabe nicht mehr als fehlgeschlagen, wenn sie ein paar Sekunden später erscheint.',
        'pt-BR': 'Correções: no Windows, o Navide agora inicia para um usuário cujo nome a página de código do sistema não consegue escrever, como um nome chinês num Windows em inglês. O selo STOP some quando o agente começa sozinho o próximo turno, uma mensagem que o Navide desiste de digitar não deixa mais restos na caixa de entrada, e `cli_open_agent` não informa mais como falha uma tarefa que apareceu alguns segundos depois.',
        'ru-RU': 'Исправления: в Windows Navide теперь запускается у пользователя, чьё имя нельзя записать в системной кодовой странице, например китайское имя в английской Windows. Значок STOP исчезает, когда агент сам начинает следующий ход, сообщение, которое Navide перестал вводить, больше не оставляет хвост в поле ввода, а `cli_open_agent` больше не сообщает о сбое задачи, появившейся на несколько секунд позже.',
        'vi-VN': 'Sửa lỗi: trên Windows, Navide nay khởi động được với người dùng có tên mà bảng mã của hệ thống không viết được, như tên tiếng Trung trên Windows tiếng Anh. Huy hiệu STOP biến mất khi agent tự bắt đầu lượt tiếp theo, tin nhắn mà Navide bỏ dở không còn để lại phần thừa trong ô nhập, và `cli_open_agent` không còn báo thất bại khi tác vụ xuất hiện trễ vài giây.',
      },
    ],
  },
  {
    version: '0.2.37',
    title: {
      'zh-TW': 'Webhook 可以啟動 Pipeline、聊天室設定改成兩欄，Pipeline 執行更穩定',
      'en-US': 'Webhooks Start Pipelines, a Two-Column Channels Page and Steadier Pipeline Runs',
      'ja-JP': 'Webhook でパイプラインを開始、2 列になったチャット連携の設定、より安定したパイプライン実行',
      'zh-CN': 'Webhook 可以启动 Pipeline、聊天室设置改为两栏，Pipeline 运行更稳定',
      'ko-KR': 'Webhook으로 파이프라인 시작, 두 칸으로 바뀐 채널 설정, 더 안정적인 파이프라인 실행',
      'es-ES': 'Los webhooks inician pipelines, una página de Channels a dos columnas y ejecuciones más estables',
      'fr-FR': 'Les webhooks lancent des pipelines, une page Canaux en deux colonnes et des exécutions plus stables',
      'de-DE': 'Webhooks starten Pipelines, eine zweispaltige Kanäle-Seite und stabilere Pipeline-Läufe',
      'pt-BR': 'Webhooks iniciam pipelines, uma página de Canais em duas colunas e execuções mais estáveis',
      'ru-RU': 'Вебхуки запускают пайплайны, страница каналов в две колонки и более стабильные запуски',
      'vi-VN': 'Webhook khởi chạy pipeline, trang Kênh hai cột và pipeline chạy ổn định hơn',
    },
    highlights: [
      {
        'zh-TW': 'Webhook：Webhook 可以啟動 Pipeline，來源可以是有簽章的 GitHub 事件，或你設定的表單頁。預設關閉，要在「設定 → Webhook」開啟，那裡也會顯示每個觸發器的活動。表單預設只有這台電腦連得到，勾選公開才對外。Webhook 執行的分格每次呼叫工具前都會先問你，除非你替該觸發器開啟無人值守；App 上鎖時不會開始執行。這一版 Webhook 只支援 Claude Code。',
        'en-US': 'Webhooks: a webhook can start a pipeline, from a signed GitHub delivery or from a form page you set up. It is off by default; turn it on in Settings → Webhooks, which also shows each trigger’s activity. A form is reachable from this computer only unless you make it public. A webhook run’s panes ask before every tool call unless you turn on unattended for that trigger, and no run starts while App Lock is on. Webhook runs use Claude Code only in this version.',
        'ja-JP': 'Webhook：署名付きの GitHub イベントや、自分で用意したフォームページから、Webhook でパイプラインを開始できるようになりました。既定ではオフで、「設定 → Webhook」でオンにします。各トリガーのアクティビティもそこに表示されます。フォームは公開にしない限り、このコンピューターからしか開けません。Webhook の実行で開くペインは、そのトリガーで無人実行をオンにしない限り、ツールを呼び出すたびに確認します。App Lock 中は実行が始まりません。このバージョンの Webhook は Claude Code のみに対応しています。',
        'zh-CN': 'Webhook：Webhook 可以启动 Pipeline，来源可以是带签名的 GitHub 事件，或你设置的表单页。默认关闭，需在“设置 → Webhook”开启，那里也会显示每个触发器的活动。表单默认只有这台电脑能访问，勾选公开才对外开放。Webhook 运行的分格每次调用工具前都会先询问你，除非你为该触发器开启无人值守；App 上锁时不会开始运行。这一版 Webhook 只支持 Claude Code。',
        'ko-KR': 'Webhook: 서명된 GitHub 이벤트나 직접 만든 양식 페이지로 Webhook이 파이프라인을 시작할 수 있습니다. 기본값은 꺼짐이며 설정 → Webhook에서 켜고, 각 트리거의 활동도 그곳에서 볼 수 있습니다. 양식은 공개로 설정하지 않으면 이 컴퓨터에서만 열립니다. Webhook 실행의 패널은 해당 트리거에서 무인 실행을 켜지 않는 한 도구를 호출할 때마다 먼저 묻고, App Lock이 켜져 있으면 실행이 시작되지 않습니다. 이번 버전의 Webhook 실행은 Claude Code만 사용합니다.',
        'es-ES': 'Webhooks: un webhook puede iniciar un pipeline, desde una entrega firmada de GitHub o desde una página de formulario que configures. Viene desactivado; actívalo en Ajustes → Webhooks, donde también ves la actividad de cada disparador. Un formulario solo es accesible desde este ordenador salvo que lo hagas público. Los paneles de una ejecución por webhook preguntan antes de cada llamada a herramienta salvo que actives el modo desatendido para ese disparador, y ninguna ejecución empieza con App Lock activado. En esta versión, las ejecuciones por webhook solo usan Claude Code.',
        'fr-FR': 'Webhooks : un webhook peut lancer un pipeline, depuis une livraison GitHub signée ou une page de formulaire que vous configurez. C’est désactivé par défaut ; activez-le dans Réglages → Webhooks, qui montre aussi l’activité de chaque déclencheur. Un formulaire n’est joignable que depuis cet ordinateur, sauf si vous le rendez public. Les panneaux d’une exécution par webhook demandent avant chaque appel d’outil, sauf si vous activez le mode sans surveillance pour ce déclencheur, et aucune exécution ne démarre quand App Lock est actif. Dans cette version, les exécutions par webhook n’utilisent que Claude Code.',
        'de-DE': 'Webhooks: Ein Webhook kann eine Pipeline starten, über eine signierte GitHub-Zustellung oder eine Formularseite, die du einrichtest. Standardmäßig aus; einschalten unter Einstellungen → Webhooks, wo auch die Aktivität jedes Auslösers steht. Ein Formular ist nur von diesem Computer aus erreichbar, außer du machst es öffentlich. Die Bereiche eines Webhook-Laufs fragen vor jedem Werkzeugaufruf, außer du schaltest für diesen Auslöser den unbeaufsichtigten Modus ein, und bei aktivem App Lock startet kein Lauf. Webhook-Läufe nutzen in dieser Version nur Claude Code.',
        'pt-BR': 'Webhooks: um webhook pode iniciar um pipeline, a partir de uma entrega assinada do GitHub ou de uma página de formulário que você configura. Vem desligado; ligue em Configurações → Webhooks, que também mostra a atividade de cada gatilho. Um formulário só é acessível deste computador, a menos que você o torne público. Os painéis de uma execução por webhook perguntam antes de cada chamada de ferramenta, a menos que você ligue o modo sem supervisão para esse gatilho, e nenhuma execução começa com o App Lock ativo. Nesta versão, execuções por webhook usam apenas o Claude Code.',
        'ru-RU': 'Вебхуки: вебхук может запустить пайплайн по подписанному событию GitHub или из страницы с формой, которую вы настроите. По умолчанию выключено; включите в разделе «Настройки → Вебхуки», где также видна активность каждого триггера. Форма доступна только с этого компьютера, если не сделать её публичной. Панели запуска по вебхуку спрашивают перед каждым вызовом инструмента, если для этого триггера не включён режим без присмотра, а при включённом App Lock запуск не начинается. В этой версии запуски по вебхуку используют только Claude Code.',
        'vi-VN': 'Webhook: webhook có thể khởi chạy pipeline, từ sự kiện GitHub có chữ ký hoặc từ trang biểu mẫu do bạn thiết lập. Mặc định tắt; bật trong Cài đặt → Webhook, nơi cũng hiển thị hoạt động của từng trình kích hoạt. Biểu mẫu chỉ truy cập được từ máy tính này trừ khi bạn đặt công khai. Các khung của lần chạy bằng webhook hỏi trước mỗi lần gọi công cụ, trừ khi bạn bật chế độ không giám sát cho trình kích hoạt đó, và không lần chạy nào bắt đầu khi App Lock đang bật. Ở phiên bản này, lần chạy bằng webhook chỉ dùng Claude Code.',
      },
      {
        'zh-TW': 'Pipeline：電腦很忙時 CLI 其實已經收到的開工指令，不會再被判定為沒送出。某個位置讓整次執行失敗時，其他位置會一起停下。「繼續」不會再把字打進正在等權限提示的分格，也就不會替你回答提示；第二次執行也不會再把任務送到第一次執行的分格。從 n8n 匯入的 Pipeline 現在會收到你輸入的任務。',
        'en-US': 'Pipelines: a kickoff the CLI took on a busy computer is no longer failed as never submitted. When one slot fails a run, the other slots stop with it. Resume no longer types into a pane waiting on a permission prompt, so it can no longer answer the prompt for you, and a second run no longer sends its task to the first run’s panes. Pipelines imported from n8n now receive the task you type.',
        'ja-JP': 'パイプライン：コンピューターが忙しいときに CLI が実際には受け取っていたキックオフが、未送信として失敗扱いされることはなくなりました。1 つのスロットが実行を失敗させると、ほかのスロットも一緒に止まります。「再開」が権限の確認待ちのペインに入力することはなくなり、あなたの代わりに確認に答えてしまうこともありません。2 回目の実行が 1 回目の実行のペインにタスクを送ることもなくなりました。n8n からインポートしたパイプラインに、入力したタスクが届くようになりました。',
        'zh-CN': 'Pipeline：电脑很忙时 CLI 其实已经收到的开工指令，不会再被判定为未发出。某个位置让整次运行失败时，其他位置会一起停下。“继续”不会再把字输入正在等待权限提示的分格，也就不会替你回答提示；第二次运行也不会再把任务发到第一次运行的分格。从 n8n 导入的 Pipeline 现在会收到你输入的任务。',
        'ko-KR': '파이프라인: 컴퓨터가 바쁠 때 CLI가 실제로 받은 시작 지시를 전송되지 않은 것으로 보고 실패 처리하지 않습니다. 한 슬롯이 실행을 실패시키면 다른 슬롯도 함께 멈춥니다. 재개가 권한 확인을 기다리는 패널에 입력하지 않으므로 사용자 대신 확인에 답하는 일이 없고, 두 번째 실행이 첫 번째 실행의 패널로 작업을 보내지도 않습니다. n8n에서 가져온 파이프라인은 이제 입력한 작업을 받습니다.',
        'es-ES': 'Pipelines: un arranque que la CLI recibió con el equipo ocupado ya no se da por fallido como no enviado. Cuando una ranura hace fallar una ejecución, las demás se detienen con ella. Reanudar ya no escribe en un panel que espera una solicitud de permiso, así que ya no puede responderla por ti, y una segunda ejecución ya no envía su tarea a los paneles de la primera. Los pipelines importados de n8n ahora reciben la tarea que escribes.',
        'fr-FR': 'Pipelines : un lancement que la CLI a bien reçu sur un ordinateur chargé n’est plus mis en échec comme jamais envoyé. Quand un emplacement fait échouer une exécution, les autres s’arrêtent avec lui. Reprendre ne tape plus dans un panneau qui attend une demande d’autorisation, et ne peut donc plus y répondre à votre place, et une deuxième exécution n’envoie plus sa tâche aux panneaux de la première. Les pipelines importés de n8n reçoivent maintenant la tâche que vous saisissez.',
        'de-DE': 'Pipelines: Ein Kickoff, den die CLI auf einem ausgelasteten Rechner angenommen hat, scheitert nicht mehr als nie abgeschickt. Lässt ein Slot einen Lauf scheitern, halten die anderen Slots mit an. Fortsetzen tippt nicht mehr in einen Bereich, der auf eine Berechtigungsabfrage wartet, und kann sie daher nicht mehr für dich beantworten, und ein zweiter Lauf schickt seine Aufgabe nicht mehr an die Bereiche des ersten. Aus n8n importierte Pipelines erhalten jetzt die Aufgabe, die du eingibst.',
        'pt-BR': 'Pipelines: um kickoff que a CLI recebeu com o computador ocupado não é mais dado como falho por nunca ter sido enviado. Quando um slot faz uma execução falhar, os outros param junto. Retomar não digita mais num painel que espera uma solicitação de permissão, então não consegue mais respondê-la por você, e uma segunda execução não envia mais a tarefa para os painéis da primeira. Pipelines importados do n8n agora recebem a tarefa que você digita.',
        'ru-RU': 'Пайплайны: стартовое задание, которое CLI принял на загруженном компьютере, больше не считается неотправленным. Когда один слот проваливает запуск, остальные останавливаются вместе с ним. «Продолжить» больше не печатает в панель, ожидающую запроса разрешения, и поэтому не может ответить на него за вас, а второй запуск больше не отправляет задание в панели первого. Пайплайны, импортированные из n8n, теперь получают задание, которое вы вводите.',
        'vi-VN': 'Pipeline: lệnh khởi đầu mà CLI đã nhận khi máy bận không còn bị coi là chưa gửi và thất bại. Khi một vị trí làm lần chạy thất bại, các vị trí khác dừng theo. Tiếp tục không còn gõ vào khung đang chờ lời nhắc cấp quyền, nên không thể trả lời lời nhắc thay bạn, và lần chạy thứ hai không còn gửi tác vụ tới các khung của lần chạy đầu. Pipeline nhập từ n8n nay nhận được tác vụ bạn nhập.',
      },
      {
        'zh-TW': '「設定 → 聊天室」改成兩欄：左邊列出每個機器人，右邊顯示選中的機器人，包括等待核准的請求、可以對話的人，以及它的聊天和分格。視窗較窄時兩欄會輪流顯示。',
        'en-US': 'Settings → Channels is now two columns: every bot on the left, and the chosen bot on the right with its requests waiting for approval, the people who can talk to it and its chats and panes. In a narrow window the two take turns.',
        'ja-JP': '「設定 → チャット連携」が 2 列になりました。左にすべてのボット、右に選んだボットが表示され、承認待ちのリクエスト、話しかけられる人、チャットとペインが並びます。ウィンドウが狭いときは 2 つが交互に表示されます。',
        'zh-CN': '“设置 → 聊天室”改为两栏：左边列出每个机器人，右边显示选中的机器人，包括等待批准的请求、可以对话的人，以及它的聊天和分格。窗口较窄时两栏会轮流显示。',
        'ko-KR': '설정 → 채널이 두 칸으로 바뀌었습니다. 왼쪽에 모든 봇이, 오른쪽에 선택한 봇이 승인 대기 중인 요청, 대화할 수 있는 사람, 채팅과 패널과 함께 표시됩니다. 창이 좁으면 두 칸이 번갈아 나타납니다.',
        'es-ES': 'Ajustes → Channels ahora tiene dos columnas: todos los bots a la izquierda y, a la derecha, el bot elegido con sus solicitudes pendientes de aprobación, las personas que pueden hablarle y sus chats y paneles. En una ventana estrecha, ambas se turnan.',
        'fr-FR': 'Réglages → Canaux passe en deux colonnes : tous les bots à gauche, et à droite le bot choisi avec ses demandes en attente d’approbation, les personnes qui peuvent lui parler, ses chats et ses panneaux. Dans une fenêtre étroite, les deux s’affichent tour à tour.',
        'de-DE': 'Einstellungen → Kanäle hat jetzt zwei Spalten: links alle Bots, rechts der gewählte Bot mit seinen Anfragen, die auf Genehmigung warten, den Personen, die mit ihm sprechen dürfen, sowie seinen Chats und Bereichen. In einem schmalen Fenster wechseln sich beide ab.',
        'pt-BR': 'Configurações → Canais agora tem duas colunas: todos os bots à esquerda e, à direita, o bot escolhido com as solicitações aguardando aprovação, as pessoas que podem falar com ele e seus chats e painéis. Numa janela estreita, as duas se alternam.',
        'ru-RU': 'Раздел «Настройки → Каналы» теперь в две колонки: слева все боты, справа выбранный бот с запросами, ожидающими одобрения, людьми, которые могут с ним общаться, а также его чатами и панелями. В узком окне колонки показываются по очереди.',
        'vi-VN': 'Cài đặt → Kênh nay có hai cột: mọi bot ở bên trái, bot đã chọn ở bên phải cùng các yêu cầu chờ phê duyệt, những người có thể trò chuyện với nó, các cuộc trò chuyện và khung của nó. Trong cửa sổ hẹp, hai cột hiển thị luân phiên.',
      },
      {
        'zh-TW': '帳號：沒有 5 小時窗口的帳號（例如 Claude Ultra）不再顯示「沒有額度資料」，改以每週剩餘額度排序。Claude 目前登入的帳號額度用完、且設定由 API key 接手時，若有只在自己資料夾登入、仍有額度的訂閱帳號，會先切到它。',
        'en-US': 'Accounts: an account with no 5-hour window, such as Claude Ultra, no longer reads as having no quota data; it ranks by its weekly headroom. When the live Claude login runs out and an API key is set to take over, a subscription account signed in in its own folder with quota left now comes before the key.',
        'ja-JP': 'アカウント：5 時間枠のないアカウント（Claude Ultra など）が「クォータのデータなし」と表示されなくなり、週の残りクォータで順位が付くようになりました。Claude の現在のログインのクォータが尽き、API キーが引き継ぐよう設定されているときは、専用フォルダーでサインインしていてクォータが残っているサブスクリプションアカウントが、キーより先に選ばれます。',
        'zh-CN': '账号：没有 5 小时窗口的账号（例如 Claude Ultra）不再显示“没有额度数据”，改为按每周剩余额度排序。Claude 当前登录的账号额度用完、且设置由 API 密钥接手时，若有只在自己文件夹登录、仍有额度的订阅账号，会先切换到它。',
        'ko-KR': '계정: 5시간 창이 없는 계정(Claude Ultra 등)이 더 이상 할당량 데이터 없음으로 표시되지 않고, 주간 남은 할당량으로 순위가 매겨집니다. 현재 Claude 로그인의 할당량이 소진되고 API 키가 이어받도록 설정되어 있을 때, 자체 폴더에서 로그인해 할당량이 남은 구독 계정이 키보다 먼저 선택됩니다.',
        'es-ES': 'Cuentas: una cuenta sin ventana de 5 horas, como Claude Ultra, ya no aparece como sin datos de cuota; se ordena por su margen semanal. Cuando el inicio de sesión activo de Claude se agota y hay una clave de API configurada para tomar el relevo, una cuenta de suscripción iniciada en su propia carpeta y con cuota disponible ahora va antes que la clave.',
        'fr-FR': 'Comptes : un compte sans fenêtre de 5 heures, comme Claude Ultra, n’apparaît plus sans données de quota ; il est classé selon sa marge hebdomadaire. Quand la connexion Claude active est épuisée et qu’une clé API doit prendre le relais, un compte d’abonnement connecté dans son propre dossier et à qui il reste du quota passe désormais avant la clé.',
        'de-DE': 'Konten: Ein Konto ohne 5-Stunden-Fenster, etwa Claude Ultra, erscheint nicht mehr als Konto ohne Kontingentdaten; es wird nach seinem wöchentlichen Spielraum eingeordnet. Ist die aktive Claude-Anmeldung aufgebraucht und soll ein API-Schlüssel übernehmen, kommt jetzt zuerst ein Abo-Konto, das in seinem eigenen Ordner angemeldet ist und noch Kontingent hat.',
        'pt-BR': 'Contas: uma conta sem janela de 5 horas, como a Claude Ultra, não aparece mais como sem dados de cota; ela é ordenada pela folga semanal. Quando o login ativo do Claude esgota e uma chave de API está configurada para assumir, uma conta de assinatura conectada na própria pasta e com cota restante agora vem antes da chave.',
        'ru-RU': 'Аккаунты: аккаунт без 5-часового окна, например Claude Ultra, больше не показывается как аккаунт без данных о квоте; он ранжируется по недельному запасу. Когда квота текущего входа в Claude исчерпана и замену должен взять API-ключ, теперь сначала выбирается аккаунт с подпиской, вошедший в своей папке и с оставшейся квотой.',
        'vi-VN': 'Tài khoản: tài khoản không có khung 5 giờ, như Claude Ultra, không còn hiển thị là không có dữ liệu hạn mức; nó được xếp theo phần hạn mức còn lại trong tuần. Khi đăng nhập Claude hiện tại hết hạn mức và khóa API được đặt để thay thế, tài khoản gói đăng ký đăng nhập trong thư mục riêng và còn hạn mức nay được chọn trước khóa.',
      },
      {
        'zh-TW': '回覆更快與其他修正：Navide 讀很長的 Claude 對話紀錄時只從上次停下的地方往下讀，並優先讀剛結束的 Claude 回合，所以在 Telegram 等回覆的人，不必再排在其他分格後面等好幾分鐘。設定精靈不再把它會幫你安裝的工具顯示成紅色錯誤；Electron 44.10.1 帶來 Node.js 10 月 21 日的安全更新。',
        'en-US': 'Faster replies and other fixes: Navide reads long Claude transcripts only from where it stopped and reads a just-finished Claude turn first, so a reply someone waits for in Telegram no longer waits minutes behind other panes. The setup wizard no longer shows tools it will install for you as red errors, and Electron 44.10.1 brings the Node.js security release of October 21.',
        'ja-JP': '返信の高速化とその他の修正：Navide は長い Claude の会話ログを前回止まったところから読むようになり、終わったばかりの Claude のターンを優先して読みます。そのため、Telegram で返信を待っている人が、ほかのペインの後ろで何分も待たされることはなくなりました。セットアップウィザードは、代わりにインストールするツールを赤いエラーとして表示しなくなりました。Electron 44.10.1 で、10 月 21 日の Node.js セキュリティリリースを取り込みました。',
        'zh-CN': '回复更快与其他修复：Navide 读很长的 Claude 对话记录时只从上次停下的地方往下读，并优先读刚结束的 Claude 回合，所以在 Telegram 等回复的人，不必再排在其他分格后面等好几分钟。设置向导不再把它会帮你安装的工具显示为红色错误；Electron 44.10.1 带来 Node.js 10 月 21 日的安全更新。',
        'ko-KR': '더 빠른 답장과 기타 수정: Navide는 긴 Claude 대화 기록을 마지막으로 멈춘 곳부터 읽고 방금 끝난 Claude 턴을 먼저 읽으므로, Telegram에서 답장을 기다리는 사람이 다른 패널 뒤에서 몇 분씩 기다리지 않습니다. 설정 마법사는 대신 설치해 줄 도구를 빨간 오류로 표시하지 않으며, Electron 44.10.1에 10월 21일 Node.js 보안 릴리스가 포함되었습니다.',
        'es-ES': 'Respuestas más rápidas y otras correcciones: Navide lee las transcripciones largas de Claude solo desde donde se detuvo y lee primero un turno de Claude recién terminado, así que una respuesta que alguien espera en Telegram ya no espera minutos detrás de otros paneles. El asistente de configuración ya no muestra como errores en rojo las herramientas que instalará por ti, y Electron 44.10.1 incorpora la versión de seguridad de Node.js del 21 de octubre.',
        'fr-FR': 'Réponses plus rapides et autres corrections : Navide ne lit plus les longues transcriptions Claude qu’à partir de là où il s’était arrêté et lit en premier un tour Claude tout juste terminé, si bien qu’une réponse attendue dans Telegram n’attend plus des minutes derrière d’autres panneaux. L’assistant de configuration n’affiche plus en rouge les outils qu’il installera pour vous, et Electron 44.10.1 apporte la version de sécurité de Node.js du 21 octobre.',
        'de-DE': 'Schnellere Antworten und weitere Korrekturen: Navide liest lange Claude-Transkripte nur ab der Stelle, an der es aufgehört hat, und liest einen gerade beendeten Claude-Durchgang zuerst, sodass eine Antwort, auf die jemand in Telegram wartet, nicht mehr minutenlang hinter anderen Bereichen wartet. Der Einrichtungsassistent zeigt Werkzeuge, die er für dich installiert, nicht mehr als rote Fehler, und Electron 44.10.1 bringt das Node.js-Sicherheitsrelease vom 21. Oktober.',
        'pt-BR': 'Respostas mais rápidas e outras correções: o Navide lê transcrições longas do Claude só a partir de onde parou e lê primeiro um turno do Claude recém-terminado, então uma resposta que alguém espera no Telegram não espera mais minutos atrás de outros painéis. O assistente de configuração não mostra mais como erros em vermelho as ferramentas que ele vai instalar para você, e o Electron 44.10.1 traz a versão de segurança do Node.js de 21 de outubro.',
        'ru-RU': 'Более быстрые ответы и другие исправления: Navide читает длинные журналы Claude только с места, где остановился, и в первую очередь читает только что завершённый ход Claude, поэтому ответ, которого ждут в Telegram, больше не ждёт минутами за другими панелями. Мастер настройки больше не показывает красными ошибками инструменты, которые он сам установит, а Electron 44.10.1 включает выпуск безопасности Node.js от 21 октября.',
        'vi-VN': 'Trả lời nhanh hơn và các sửa lỗi khác: Navide chỉ đọc bản ghi Claude dài từ chỗ đã dừng và ưu tiên đọc lượt Claude vừa kết thúc, nên câu trả lời mà ai đó đang chờ trên Telegram không còn phải chờ vài phút sau các khung khác. Trình hướng dẫn thiết lập không còn hiển thị các công cụ nó sẽ cài giúp bạn như lỗi màu đỏ, và Electron 44.10.1 mang theo bản phát hành bảo mật Node.js ngày 21 tháng 10.',
      },
    ],
  },
  {
    version: '0.2.36',
    title: {
      'zh-TW': 'API key 帳號、可自訂的工作台，以及 Navide 外掛快捷鍵',
      'en-US': 'API Key Accounts, a Workbench You Can Shape and Shortcuts for Navide Plugins',
      'ja-JP': 'API キーアカウント、カスタマイズできるワークベンチ、Navide プラグインのショートカット',
      'zh-CN': 'API 密钥账号、可自定义的工作台，以及 Navide 插件快捷键',
      'ko-KR': 'API 키 계정, 직접 꾸미는 워크벤치, Navide 플러그인 단축키',
      'es-ES': 'Cuentas con clave de API, un espacio de trabajo a tu medida y atajos para plugins de Navide',
      'fr-FR': 'Comptes à clé API, un espace de travail personnalisable et des raccourcis pour les plugins Navide',
      'de-DE': 'API-Schlüssel-Konten, eine anpassbare Arbeitsfläche und Tastenkürzel für Navide-Plugins',
      'pt-BR': 'Contas com chave de API, um ambiente de trabalho sob medida e atalhos para plugins do Navide',
      'ru-RU': 'Аккаунты с API-ключом, настраиваемая рабочая область и горячие клавиши для плагинов Navide',
      'vi-VN': 'Tài khoản khóa API, bàn làm việc tùy chỉnh và phím tắt cho plugin Navide',
    },
    highlights: [
      {
        'zh-TW': 'API key 帳號：Claude Code 和 Codex 現在可以用 API key 按用量計費，在「設定 → 帳號」按「+ 新增帳號」即可加入。額度用完時自動切過去的功能預設關閉，要逐帳號開啟。訂閱額度恢復時只會提示，不會自動切回。',
        'en-US': 'API key accounts: Claude Code and Codex can now run on an API key, billed by usage. Add one with + Add account in Settings → Accounts. Switching to it automatically when quota runs out is off by default and turned on per account. When subscription quota comes back, Navide only tells you; it does not switch back on its own.',
        'ja-JP': 'API キーアカウント：Claude Code と Codex は API キーでも動かせるようになりました。料金は従量課金です。「設定 → アカウント」の「+ アカウントを追加」から追加できます。クォータを使い切ったときの自動切り替えは既定でオフで、アカウントごとにオンにします。サブスクリプションのクォータが戻っても通知するだけで、自動では戻しません。',
        'zh-CN': 'API 密钥账号：Claude Code 和 Codex 现在可以使用 API 密钥，按用量计费。在“设置 → 账号”点“+ 添加账号”即可加入。额度用完时自动切换到它的功能默认关闭，需逐个账号开启。订阅额度恢复时只会提示，不会自动切回。',
        'ko-KR': 'API 키 계정: 이제 Claude Code와 Codex를 API 키로 실행할 수 있으며, 요금은 사용량 기준입니다. 설정 → 계정의 + 계정 추가에서 추가합니다. 할당량이 소진될 때 자동으로 전환하는 기능은 기본적으로 꺼져 있고 계정별로 켭니다. 구독 할당량이 돌아와도 알려 주기만 하고 자동으로 되돌리지 않습니다.',
        'es-ES': 'Cuentas con clave de API: Claude Code y Codex ahora pueden funcionar con una clave de API, con facturación por uso. Añádela con + Añadir cuenta en Ajustes → Cuentas. El cambio automático cuando se agota la cuota viene desactivado y se activa cuenta por cuenta. Cuando vuelve la cuota de la suscripción, Navide solo te avisa; no vuelve atrás por su cuenta.',
        'fr-FR': 'Comptes à clé API : Claude Code et Codex peuvent désormais fonctionner avec une clé API, facturée à l’usage. Ajoutez-la avec + Ajouter un compte dans Réglages → Comptes. Le basculement automatique à l’épuisement du quota est désactivé par défaut et s’active compte par compte. Quand le quota de l’abonnement revient, Navide vous prévient seulement ; il ne rebascule pas de lui-même.',
        'de-DE': 'API-Schlüssel-Konten: Claude Code und Codex laufen jetzt auch mit einem API-Schlüssel, abgerechnet nach Nutzung. Hinzufügen unter Einstellungen → Konten mit + Konto hinzufügen. Der automatische Wechsel bei aufgebrauchtem Kontingent ist standardmäßig aus und wird pro Konto eingeschaltet. Kommt das Abo-Kontingent zurück, weist Navide nur darauf hin und wechselt nicht von selbst zurück.',
        'pt-BR': 'Contas com chave de API: o Claude Code e o Codex agora podem usar uma chave de API, com cobrança por uso. Adicione em Configurações → Contas, com + Adicionar conta. A troca automática quando a cota acaba vem desligada e é ativada conta a conta. Quando a cota da assinatura volta, o Navide apenas avisa; ele não volta sozinho.',
        'ru-RU': 'Аккаунты с API-ключом: Claude Code и Codex теперь могут работать по API-ключу с оплатой по использованию. Добавить его можно через «+ Добавить аккаунт» в разделе «Настройки → Аккаунты». Автоматическое переключение при исчерпании квоты по умолчанию выключено и включается для каждого аккаунта отдельно. Когда квота подписки восстанавливается, Navide только сообщает об этом и сам обратно не переключает.',
        'vi-VN': 'Tài khoản khóa API: Claude Code và Codex nay có thể chạy bằng khóa API, tính phí theo mức dùng. Thêm bằng + Thêm tài khoản trong Cài đặt → Tài khoản. Tự động chuyển khi hết hạn mức mặc định tắt và được bật theo từng tài khoản. Khi hạn mức gói đăng ký trở lại, Navide chỉ thông báo, không tự chuyển về.',
      },
      {
        'zh-TW': 'API key 只存本機，不經 Navide Cloud。金鑰只會送到發行它的廠商：CLI 呼叫時，以及你按「測試金鑰」時。存放位置和分格裡的程式能否取得金鑰，隱私文件有完整說明。',
        'en-US': 'Your API key is stored only on this computer and does not go through Navide Cloud. It goes only to the vendor that issued it: when the CLI makes a call, and when you press Test key. The privacy document says exactly where it is kept and how programs in a pane can reach it.',
        'ja-JP': 'API キーはこのコンピューターにのみ保存され、Navide Cloud を経由しません。キーが送られるのは発行元のベンダーだけで、CLI が呼び出すときと「キーをテスト」を押したときです。保存場所と、ペイン内のプログラムがキーを取得できる点は、プライバシー文書に詳しく記載しています。',
        'zh-CN': 'API 密钥只保存在本机，不经过 Navide Cloud。密钥只会发送给签发它的厂商：CLI 调用时，以及你点击“测试密钥”时。存放位置以及分格中的程序如何取得密钥，隐私文档有完整说明。',
        'ko-KR': 'API 키는 이 컴퓨터에만 저장되며 Navide Cloud를 거치지 않습니다. 키는 발급한 공급업체로만 전송됩니다. CLI가 호출할 때와 키 테스트를 누를 때입니다. 저장 위치와 패널 안의 프로그램이 키에 접근하는 방식은 개인정보 문서에 자세히 나와 있습니다.',
        'es-ES': 'Tu clave de API se guarda solo en este ordenador y no pasa por Navide Cloud. Solo se envía al proveedor que la emitió: cuando la CLI hace una llamada y cuando pulsas Probar clave. El documento de privacidad detalla dónde se guarda y cómo pueden llegar a ella los programas de un panel.',
        'fr-FR': 'Votre clé API est stockée uniquement sur cet ordinateur et ne passe pas par Navide Cloud. Elle n’est envoyée qu’au fournisseur qui l’a émise : quand la CLI effectue un appel et quand vous appuyez sur Tester la clé. Le document de confidentialité précise où elle est conservée et comment les programmes d’un panneau peuvent y accéder.',
        'de-DE': 'Der API-Schlüssel wird nur auf diesem Computer gespeichert und läuft nicht über Navide Cloud. Er geht nur an den Anbieter, der ihn ausgestellt hat: bei Aufrufen der CLI und wenn du Schlüssel testen drückst. Die Datenschutzdokumentation beschreibt genau, wo er liegt und wie Programme in einem Bereich an ihn gelangen.',
        'pt-BR': 'Sua chave de API fica guardada só neste computador e não passa pelo Navide Cloud. Ela vai apenas para o fornecedor que a emitiu: quando a CLI faz uma chamada e quando você aperta Testar chave. O documento de privacidade detalha onde ela fica e como os programas de um painel podem chegar até ela.',
        'ru-RU': 'API-ключ хранится только на этом компьютере и не проходит через Navide Cloud. Он отправляется только поставщику, который его выдал: при вызовах CLI и при нажатии «Проверить ключ». Где он хранится и как программы в панели могут его получить, подробно описано в документе о конфиденциальности.',
        'vi-VN': 'Khóa API chỉ lưu trên máy tính này và không đi qua Navide Cloud. Khóa chỉ được gửi tới nhà cung cấp đã cấp nó: khi CLI thực hiện lệnh gọi và khi bạn nhấn Kiểm tra khóa. Tài liệu quyền riêng tư nêu rõ nơi lưu khóa và cách các chương trình trong khung có thể lấy khóa.',
      },
      {
        'zh-TW': '花費：Agent 不能自己選 API key 帳號，但你把新分格設成 API key 後，Agent 開的分格會跟隨這個預設，子分格也會繼承。花費的真正上限是官方後台的設定。Navide 的每月預算備註不是硬上限，這一版也只會記下金額，不會統計花費或發出通知，建議先在後台設好上限。',
        'en-US': 'Spending: agents cannot pick an API key account themselves, but once you set new panes to an API key, the panes agents open follow that default, and so do their child panes. The real spending limit is the one you set in the vendor’s console. Navide’s monthly budget note is not a hard limit, and in this version it only saves the amount: it does not track spending or alert you. Set a limit in the console first.',
        'ja-JP': '費用：Agent が自分で API キーアカウントを選ぶことはできません。ただし、新しいペインを API キーに設定すると、Agent が開くペインはその既定に従い、子ペインも引き継ぎます。費用の本当の上限はベンダーの管理画面の設定です。Navide の毎月の予算メモは厳密な上限ではなく、このバージョンでは金額を保存するだけで、費用の集計も通知も行いません。先に管理画面で上限を設定することをおすすめします。',
        'zh-CN': '费用：Agent 不能自行选择 API 密钥账号，但你把新分格设为 API 密钥后，Agent 打开的分格会跟随这个默认设置，子分格也会继承。费用的真正上限是厂商后台的设置。Navide 的每月预算备注不是硬性上限，这一版也只会记下金额，不会统计费用或发出通知，建议先在后台设好上限。',
        'ko-KR': '비용: 에이전트가 API 키 계정을 직접 고를 수는 없지만, 새 패널을 API 키로 설정하면 에이전트가 여는 패널도 그 기본값을 따르고 하위 패널도 이어받습니다. 실제 지출 한도는 공급업체 콘솔의 설정입니다. Navide의 월간 예산 메모는 강제 한도가 아니며, 이번 버전에서는 금액만 저장할 뿐 지출을 집계하거나 알리지 않습니다. 콘솔에서 먼저 한도를 설정하세요.',
        'es-ES': 'Gasto: los agentes no pueden elegir por sí mismos una cuenta con clave de API, pero si configuras los paneles nuevos con una clave, los paneles que abran los agentes siguen ese valor predeterminado, y también sus paneles hijos. El límite real de gasto es el que fijes en la consola del proveedor. La nota de presupuesto mensual de Navide no es un límite estricto y, en esta versión, solo guarda el importe: no mide el gasto ni avisa. Fija primero un límite en la consola.',
        'fr-FR': 'Dépenses : les agents ne peuvent pas choisir eux-mêmes un compte à clé API, mais dès que vous réglez les nouveaux panneaux sur une clé, les panneaux ouverts par les agents suivent ce réglage, tout comme leurs panneaux enfants. La vraie limite de dépense est celle que vous fixez dans la console du fournisseur. La note de budget mensuel de Navide n’est pas une limite stricte et, dans cette version, elle enregistre seulement le montant : il ne suit pas les dépenses et n’envoie aucune alerte. Fixez d’abord une limite dans la console.',
        'de-DE': 'Kosten: Agents können ein API-Schlüssel-Konto nicht selbst wählen. Stellst du neue Bereiche aber auf einen API-Schlüssel um, folgen die von Agents geöffneten Bereiche dieser Vorgabe, ebenso deren Unterbereiche. Die echte Ausgabengrenze ist die in der Konsole des Anbieters. Die monatliche Budgetnotiz von Navide ist keine harte Grenze und speichert in dieser Version nur den Betrag: Sie erfasst keine Ausgaben und warnt nicht. Lege zuerst in der Konsole eine Grenze fest.',
        'pt-BR': 'Gastos: os agentes não podem escolher sozinhos uma conta com chave de API, mas, se você definir os novos painéis com uma chave, os painéis que eles abrirem seguem esse padrão, assim como os painéis filhos. O limite real de gastos é o que você define no console do fornecedor. A nota de orçamento mensal do Navide não é um limite rígido e, nesta versão, apenas guarda o valor: não acompanha gastos nem avisa. Defina primeiro um limite no console.',
        'ru-RU': 'Расходы: агенты не могут сами выбрать аккаунт с API-ключом, но если вы назначите API-ключ для новых панелей, панели, открытые агентами, будут следовать этому значению, как и их дочерние панели. Настоящий предел расходов задаётся в консоли поставщика. Заметка о месячном бюджете в Navide не является жёстким пределом, а в этой версии только сохраняет сумму: расходы не считаются, уведомлений нет. Сначала задайте предел в консоли.',
        'vi-VN': 'Chi phí: agent không thể tự chọn tài khoản khóa API, nhưng khi bạn đặt khung mới dùng khóa API, các khung do agent mở sẽ theo mặc định đó, và khung con cũng kế thừa. Giới hạn chi tiêu thực sự là thiết lập trong bảng điều khiển của nhà cung cấp. Ghi chú ngân sách hằng tháng của Navide không phải giới hạn cứng, và ở phiên bản này chỉ lưu số tiền: không theo dõi chi tiêu cũng không cảnh báo. Hãy đặt giới hạn trong bảng điều khiển trước.',
      },
      {
        'zh-TW': '已知限制：Claude API key 帳號第一版不支援 Windows。Codex API key 帳號尚未經真 key 實測，歡迎回報問題。使用中的帳號額度不足時，只在自己資料夾登入的訂閱帳號不算候選，所以即使它還有額度，仍可能切到 API key。降回舊版時，點 API key 帳號會清掉目前的登入，切回原帳號可以恢復；建議降版前先刪除 API key 帳號。',
        'en-US': 'Known limits: Claude API key accounts do not support Windows in this first version. Codex API key accounts have not been tested with a real key yet, so please report any problems. When the account in use runs short, a subscription account signed in only in its own folder does not count as a candidate, even with quota left, so Navide may still switch to an API key. After downgrading, clicking an API key account clears the current login; switching back to your original account restores it. Delete API key accounts before you downgrade.',
        'ja-JP': '既知の制限：Claude の API キーアカウントは、最初のバージョンでは Windows に対応していません。Codex の API キーアカウントは実際のキーでの検証がまだなので、問題があればお知らせください。使用中のアカウントのクォータが足りないとき、専用フォルダーでのみサインインしているサブスクリプションアカウントは、クォータが残っていても候補にならないため、API キーに切り替わることがあります。旧バージョンに戻した場合、API キーアカウントをクリックすると現在のログインが消去されます。元のアカウントに切り替えると復元できます。ダウングレードの前に API キーアカウントを削除することをおすすめします。',
        'zh-CN': '已知限制：Claude API 密钥账号第一版不支持 Windows。Codex API 密钥账号尚未使用真实密钥实测，欢迎反馈问题。使用中的账号额度不足时，只在自己文件夹登录的订阅账号不算候选，即使还有额度，也可能切换到 API 密钥。降回旧版后，点击 API 密钥账号会清除当前登录，切回原账号即可恢复；建议降级前先删除 API 密钥账号。',
        'ko-KR': '알려진 제한: Claude API 키 계정은 첫 버전에서 Windows를 지원하지 않습니다. Codex API 키 계정은 아직 실제 키로 검증되지 않았으니 문제가 있으면 알려 주세요. 사용 중인 계정의 할당량이 부족할 때, 자체 폴더에서만 로그인한 구독 계정은 할당량이 남아 있어도 후보가 아니므로 API 키로 전환될 수 있습니다. 이전 버전으로 되돌린 뒤 API 키 계정을 클릭하면 현재 로그인이 지워지며, 원래 계정으로 전환하면 복구됩니다. 다운그레이드 전에 API 키 계정을 삭제하세요.',
        'es-ES': 'Límites conocidos: las cuentas con clave de API de Claude no admiten Windows en esta primera versión. Las cuentas con clave de API de Codex aún no se han probado con una clave real, así que avísanos de cualquier problema. Cuando la cuenta en uso se queda corta, una cuenta de suscripción iniciada solo en su propia carpeta no cuenta como candidata, aunque le quede cuota, y Navide aún puede cambiar a una clave de API. Tras volver a una versión anterior, hacer clic en una cuenta con clave de API borra el inicio de sesión actual; al volver a tu cuenta original se recupera. Elimina las cuentas con clave de API antes de volver atrás.',
        'fr-FR': 'Limites connues : les comptes à clé API Claude ne prennent pas en charge Windows dans cette première version. Les comptes à clé API Codex n’ont pas encore été testés avec une vraie clé, signalez-nous tout problème. Quand le compte utilisé arrive à court, un compte d’abonnement connecté uniquement dans son propre dossier ne compte pas comme candidat, même s’il lui reste du quota, et Navide peut quand même basculer vers une clé API. Après un retour à une ancienne version, cliquer sur un compte à clé API efface la connexion actuelle ; revenir à votre compte d’origine la restaure. Supprimez les comptes à clé API avant de revenir en arrière.',
        'de-DE': 'Bekannte Einschränkungen: Claude-API-Schlüssel-Konten unterstützen Windows in dieser ersten Version nicht. Codex-API-Schlüssel-Konten wurden noch nicht mit einem echten Schlüssel getestet, melde Probleme also gern. Wird das Kontingent des aktiven Kontos knapp, zählt ein Abo-Konto, das nur in seinem eigenen Ordner angemeldet ist, nicht als Kandidat, auch wenn es noch Kontingent hat; Navide kann also trotzdem zu einem API-Schlüssel wechseln. Nach einem Downgrade löscht ein Klick auf ein API-Schlüssel-Konto die aktuelle Anmeldung; der Wechsel zurück zum ursprünglichen Konto stellt sie wieder her. Lösche API-Schlüssel-Konten vor einem Downgrade.',
        'pt-BR': 'Limites conhecidos: as contas com chave de API do Claude não têm suporte a Windows nesta primeira versão. As contas com chave de API do Codex ainda não foram testadas com uma chave real, então avise se encontrar problemas. Quando a conta em uso fica sem cota suficiente, uma conta de assinatura conectada apenas na própria pasta não conta como candidata, mesmo com cota restante, e o Navide ainda pode trocar para uma chave de API. Depois de voltar a uma versão anterior, clicar em uma conta com chave de API apaga o login atual; voltar à conta original o restaura. Exclua as contas com chave de API antes de voltar de versão.',
        'ru-RU': 'Известные ограничения: аккаунты Claude с API-ключом в этой первой версии не поддерживают Windows. Аккаунты Codex с API-ключом ещё не проверены на настоящем ключе, поэтому сообщайте о проблемах. Когда квоты текущего аккаунта не хватает, аккаунт с подпиской, вошедший только в своей папке, не считается кандидатом, даже если квота у него есть, поэтому Navide всё равно может переключиться на API-ключ. После возврата на старую версию нажатие на аккаунт с API-ключом сбрасывает текущий вход; переключение на исходный аккаунт восстанавливает его. Перед откатом удалите аккаунты с API-ключом.',
        'vi-VN': 'Giới hạn đã biết: tài khoản khóa API của Claude chưa hỗ trợ Windows ở phiên bản đầu tiên. Tài khoản khóa API của Codex chưa được kiểm thử bằng khóa thật, hãy báo lại nếu gặp sự cố. Khi tài khoản đang dùng không đủ hạn mức, tài khoản gói đăng ký chỉ đăng nhập trong thư mục riêng không được tính là ứng viên, dù vẫn còn hạn mức, nên Navide vẫn có thể chuyển sang khóa API. Sau khi hạ phiên bản, nhấp vào tài khoản khóa API sẽ xóa đăng nhập hiện tại; chuyển lại tài khoản ban đầu sẽ khôi phục. Hãy xóa tài khoản khóa API trước khi hạ phiên bản.',
      },
      {
        'zh-TW': '工作台：「設定 → 版面」可以新增動作按鈕，放在舞台分頁列右端，一次執行一個或依序執行多個動作。專案也能用 `.navide/workbench.json` 建議按鈕、版面和 Navide 外掛；你看過並接受那份內容後才會生效，檔案之後有變動就要重新審閱。沒有按鈕也沒有這個檔案時，一切照舊。',
        'en-US': 'Workbench: Settings → Layout adds action buttons at the right end of the stage tabs, each running one action or several in order. A project can suggest buttons, a layout and Navide plugins in `.navide/workbench.json`; nothing applies until you review and accept that exact content, and any later change needs a new review. With no buttons and no file, nothing changes.',
        'ja-JP': 'ワークベンチ：「設定 → レイアウト」でアクションボタンを追加できます。ボタンはステージタブの右端に並び、1 つのアクション、または複数のアクションを順に実行します。プロジェクトは `.navide/workbench.json` でボタン、レイアウト、Navide プラグインを提案できますが、内容を確認して受け入れるまでは適用されず、ファイルが変わると確認し直しになります。ボタンもファイルもなければ、何も変わりません。',
        'zh-CN': '工作台：“设置 → 版面”可以添加操作按钮，显示在舞台标签栏右端，一次执行一个或按顺序执行多个操作。项目也能用 `.navide/workbench.json` 建议按钮、版面和 Navide 插件；你查看并接受该内容后才会生效，文件之后有改动就要重新审阅。没有按钮也没有这个文件时，一切照旧。',
        'ko-KR': '워크벤치: 설정 → 레이아웃에서 스테이지 탭 오른쪽 끝에 작업 버튼을 추가할 수 있으며, 버튼 하나로 작업 하나 또는 여러 작업을 순서대로 실행합니다. 프로젝트는 `.navide/workbench.json`으로 버튼, 레이아웃, Navide 플러그인을 제안할 수 있지만 그 내용을 검토하고 수락하기 전에는 적용되지 않으며, 파일이 바뀌면 다시 검토해야 합니다. 버튼도 파일도 없으면 아무것도 바뀌지 않습니다.',
        'es-ES': 'Espacio de trabajo: Ajustes → Disposición añade botones de acción al final de las pestañas de etapa, que ejecutan una acción o varias en orden. Un proyecto puede sugerir botones, una disposición y plugins de Navide en `.navide/workbench.json`; nada se aplica hasta que revises y aceptes ese contenido exacto, y cualquier cambio posterior exige una nueva revisión. Sin botones ni archivo, nada cambia.',
        'fr-FR': 'Espace de travail : Réglages → Disposition ajoute des boutons d’action au bout des onglets d’étape, chacun lançant une action ou plusieurs à la suite. Un projet peut suggérer des boutons, une disposition et des plugins Navide dans `.navide/workbench.json` ; rien ne s’applique avant que vous ayez examiné et accepté ce contenu exact, et toute modification ultérieure demande un nouvel examen. Sans bouton ni fichier, rien ne change.',
        'de-DE': 'Arbeitsfläche: Unter Einstellungen → Layout lassen sich Aktionsschaltflächen am rechten Ende der Stage-Tabs hinzufügen, die eine Aktion oder mehrere nacheinander ausführen. Ein Projekt kann in `.navide/workbench.json` Schaltflächen, ein Layout und Navide-Plugins vorschlagen; nichts davon gilt, bevor du genau diesen Inhalt geprüft und akzeptiert hast, und jede spätere Änderung braucht eine neue Prüfung. Ohne Schaltflächen und ohne Datei ändert sich nichts.',
        'pt-BR': 'Ambiente de trabalho: Configurações → Layout adiciona botões de ação no fim das abas de estágio, que executam uma ação ou várias em ordem. Um projeto pode sugerir botões, um layout e plugins do Navide em `.navide/workbench.json`; nada é aplicado até você revisar e aceitar exatamente esse conteúdo, e qualquer mudança posterior exige nova revisão. Sem botões e sem arquivo, nada muda.',
        'ru-RU': 'Рабочая область: в разделе «Настройки → Макет» можно добавить кнопки действий в правом конце вкладок этапов; кнопка запускает одно действие или несколько по порядку. Проект может предложить кнопки, макет и плагины Navide в файле `.navide/workbench.json`; ничего не применяется, пока вы не проверите и не примете именно это содержимое, а любое изменение потребует новой проверки. Без кнопок и файла ничего не меняется.',
        'vi-VN': 'Bàn làm việc: Cài đặt → Bố cục thêm nút hành động ở cuối hàng tab giai đoạn, mỗi nút chạy một hành động hoặc nhiều hành động theo thứ tự. Dự án có thể đề xuất nút, bố cục và plugin Navide trong `.navide/workbench.json`; không gì được áp dụng cho đến khi bạn xem xét và chấp nhận đúng nội dung đó, và mọi thay đổi sau này cần xem xét lại. Không có nút và không có tệp thì không có gì thay đổi.',
      },
      {
        'zh-TW': 'Navide 外掛：外掛可以宣告指令，由你在「設定 → 快捷鍵」綁定按鍵，Agent 不能執行這些指令。Mini-IDE 的快速開啟和 AI CLI 終端機的 ⌘ 點擊，現在能辨識 `OrderService.php:137-158` 和 `#L10-L20`，直接開到該行。',
        'en-US': 'Navide plugins: a plugin can declare commands you bind to keys in Settings → Shortcuts; agents cannot run them. Mini-IDE Quick Open and ⌘-click in the AI CLI terminal now understand `OrderService.php:137-158` and `#L10-L20` and open at that line.',
        'ja-JP': 'Navide プラグイン：プラグインはコマンドを宣言でき、「設定 → ショートカット」でキーに割り当てられます。agent はこれらのコマンドを実行できません。Mini-IDE のクイックオープンと AI CLI ターミナルの ⌘ クリックは、`OrderService.php:137-158` や `#L10-L20` を認識し、その行を直接開きます。',
        'zh-CN': 'Navide 插件：插件可以声明命令，由你在“设置 → 快捷键”绑定按键，Agent 不能执行这些命令。Mini-IDE 的快速打开和 AI CLI 终端的 ⌘ 点击，现在能识别 `OrderService.php:137-158` 和 `#L10-L20`，直接打开到该行。',
        'ko-KR': 'Navide 플러그인: 플러그인이 명령을 선언하면 설정 → 단축키에서 키에 연결할 수 있습니다. 에이전트는 이 명령을 실행할 수 없습니다. Mini-IDE 빠른 열기와 AI CLI 터미널의 ⌘ 클릭은 이제 `OrderService.php:137-158`과 `#L10-L20`을 인식해 해당 줄을 엽니다.',
        'es-ES': 'Plugins de Navide: un plugin puede declarar comandos que asignas a teclas en Ajustes → Atajos; los agentes no pueden ejecutarlos. Apertura rápida de Mini-IDE y ⌘-clic en la terminal de la CLI de IA ahora entienden `OrderService.php:137-158` y `#L10-L20`, y abren en esa línea.',
        'fr-FR': 'Plugins Navide : un plugin peut déclarer des commandes que vous associez à des touches dans Réglages → Raccourcis ; les agents ne peuvent pas les exécuter. L’ouverture rapide de Mini-IDE et le ⌘-clic dans le terminal de la CLI IA comprennent désormais `OrderService.php:137-158` et `#L10-L20`, et ouvrent à cette ligne.',
        'de-DE': 'Navide-Plugins: Ein Plugin kann Befehle deklarieren, die du unter Einstellungen → Tastenkombinationen belegst; Agents können sie nicht ausführen. Quick Open in Mini-IDE und ⌘-Klick im AI-CLI-Terminal verstehen jetzt `OrderService.php:137-158` und `#L10-L20` und öffnen an dieser Zeile.',
        'pt-BR': 'Plugins do Navide: um plugin pode declarar comandos que você associa a teclas em Configurações → Atalhos; os agentes não podem executá-los. A Abertura Rápida do Mini-IDE e o ⌘-clique no terminal da CLI de IA agora entendem `OrderService.php:137-158` e `#L10-L20` e abrem nessa linha.',
        'ru-RU': 'Плагины Navide: плагин может объявлять команды, которые вы назначаете на клавиши в разделе «Настройки → Сочетания клавиш»; агенты не могут их запускать. Быстрое открытие в Mini-IDE и ⌘-клик в терминале AI CLI теперь понимают `OrderService.php:137-158` и `#L10-L20` и открывают файл на этой строке.',
        'vi-VN': 'Plugin Navide: plugin có thể khai báo lệnh để bạn gán phím trong Cài đặt → Phím tắt; agent không thể chạy các lệnh này. Mở nhanh của Mini-IDE và ⌘-nhấp trong terminal AI CLI nay hiểu `OrderService.php:137-158` và `#L10-L20`, rồi mở tới đúng dòng.',
      },
      {
        'zh-TW': 'Pipeline：n8n 匯入現在會照實處理有多個輸出、但不是 IF 或 Switch 的節點（例如 Compare Datasets）。小範圍會折成一個步驟，太大的範圍會標成待審查。',
        'en-US': 'Pipelines: n8n import is now honest about nodes with several outputs that are neither IF nor Switch, such as Compare Datasets. A small region folds into one step, and one too large to fold is marked for review.',
        'ja-JP': 'パイプライン：n8n のインポートで、IF でも Switch でもない複数出力のノード（Compare Datasets など）を正確に扱うようになりました。小さな範囲は 1 つのステップにまとめ、大きすぎる範囲は要レビューとして示します。',
        'zh-CN': 'Pipeline：n8n 导入现在会如实处理有多个输出、但不是 IF 或 Switch 的节点（例如 Compare Datasets）。小范围会合并成一个步骤，过大的范围会标记为待审查。',
        'ko-KR': '파이프라인: n8n 가져오기가 이제 IF나 Switch가 아니면서 출력이 여러 개인 노드(Compare Datasets 등)를 정확히 다룹니다. 작은 영역은 한 단계로 묶고, 묶기에 너무 큰 영역은 검토 필요로 표시합니다.',
        'es-ES': 'Pipelines: la importación de n8n ahora trata con exactitud los nodos con varias salidas que no son IF ni Switch, como Compare Datasets. Una región pequeña se pliega en un paso, y una demasiado grande se marca para revisión.',
        'fr-FR': 'Pipelines : l’import n8n traite désormais fidèlement les nœuds à plusieurs sorties qui ne sont ni IF ni Switch, comme Compare Datasets. Une petite région est repliée en une étape, et une région trop grande est marquée à examiner.',
        'de-DE': 'Pipelines: Der n8n-Import behandelt Knoten mit mehreren Ausgängen, die weder IF noch Switch sind, etwa Compare Datasets, jetzt korrekt. Ein kleiner Bereich wird zu einem Schritt zusammengefasst, ein zu großer zur Prüfung markiert.',
        'pt-BR': 'Pipelines: a importação do n8n agora trata com precisão nós com várias saídas que não são IF nem Switch, como Compare Datasets. Uma região pequena vira uma etapa, e uma grande demais é marcada para revisão.',
        'ru-RU': 'Пайплайны: импорт из n8n теперь честно обрабатывает узлы с несколькими выходами, которые не являются IF или Switch, например Compare Datasets. Небольшая область сворачивается в один шаг, а слишком большая помечается для проверки.',
        'vi-VN': 'Pipeline: nhập n8n nay xử lý đúng các nút có nhiều đầu ra nhưng không phải IF hay Switch, như Compare Datasets. Vùng nhỏ được gộp thành một bước, vùng quá lớn được đánh dấu cần xem xét.',
      },
    ],
  },
  {
    version: '0.2.35',
    title: {
      'zh-TW': 'Navide Browser 隨 App 內建，Plans 可以直接編輯，App 上鎖支援 Windows Hello，Telegram 更安全',
      'en-US': 'Navide Browser Built In, Plans You Can Edit, Windows Hello for App Lock and Safer Telegram',
      'ja-JP': 'Navide Browser を標準搭載、プランを直接編集、App Lock は Windows Hello に対応、Telegram はより安全に',
    },
    highlights: [
      {
        'zh-TW': 'Navide Browser：現在隨 App 內建並預設啟用，不必再到 Navide Marketplace 安裝，按 ⌘⇧X（Windows 和 Linux 是 Ctrl+Shift+X）就能開啟。Space 現在有分頁，可以「並排顯示」最多 9 個 Space，或「一次一個」全尺寸顯示；每個 Space 會顯示開啟中的對話框和 agent 上傳過的每個檔案。agent 多了 8 個工具，包括分頁、等待、回應對話框和上傳工作區內的檔案。agent 工具由「設定 → Navide 外掛」的「允許 agent 呼叫官方 Navide 外掛的工具」控制，預設開啟；整個 Navide Browser 也可以在同一頁停用。',
        'en-US': 'Navide Browser: it now ships with the App and is on by default, with no Navide Marketplace install, and ⌘⇧X (Ctrl+Shift+X on Windows and Linux) opens it. Spaces have tabs and can run Side by Side, up to 9 at once, or One at a Time at full size; each Space shows an open dialog and every file the agent uploaded. Agents gain 8 tools, including tabs, waiting, answering dialogs and uploading files from the workspace. Let agents call tools from first-party Navide plugins, on by default in Settings → Navide Plugins, controls those tools, and Navide Browser can be disabled on the same page.',
        'ja-JP': 'Navide Browser：App に標準搭載され、既定で有効になりました。Navide Marketplace からのインストールは不要で、⌘⇧X（Windows と Linux では Ctrl+Shift+X）で開けます。Space にタブが付き、最大 9 個を「並べて表示」するか、「1 つずつ表示」で全画面に表示できます。各 Space には、開いているダイアログと agent がアップロードしたすべてのファイルが表示されます。agent のツールは 8 つ増え、タブ操作、待機、ダイアログへの応答、ワークスペース内のファイルのアップロードなどができます。これらのツールは「設定 → Navide プラグイン」の「エージェントに純正 Navide プラグインのツール呼び出しを許可」で切り替えられ、既定でオンです。Navide Browser 自体も同じページで無効にできます。',
      },
      {
        'zh-TW': 'Plans：在 Plan 視圖按 HTML 計畫上方的「編輯文件」，就能直接修改整份文件，變更會自動存檔。agent 改到你正在編輯的段落時，會跳出對話框讓你選要保留哪一版，不會互相覆蓋。每次變更都會留下版本：「歷史」列出修改者（你、哪個 agent 分格，或 Plans 以外的修改）和原因，可以看「差異」或「還原」。還原只換內文，階段、核准狀態、待辦和審查留言都維持現在的樣子。已核准的計畫內文被改過時會顯示「核准後已修改」，點一下就能比對。',
        'en-US': 'Plans: Edit document above an HTML plan in the Plan view makes the whole document editable, and changes save by themselves. If an agent changes the section you are editing, a dialog lets you choose which version to keep, so neither overwrites the other. Every change now keeps a version: History shows who made it (you, a named agent pane, or a change outside Plans) and why, with Diff and Restore. Restore brings back the text only and keeps the stage, approval, todos and review notes. An approved plan whose text changed shows Changed since approval; click it to compare.',
        'ja-JP': 'プラン：Plan ビューで HTML プランの上にある「ドキュメントを編集」を押すと、ドキュメント全体を直接編集でき、変更は自動で保存されます。編集中のセクションを agent が変更したときは、ダイアログでどちらの版を残すかを選べるので、互いに上書きされることはありません。変更のたびに版が残ります。「履歴」には、変更した人（あなた、どの agent pane か、または Plans の外での変更）と理由が表示され、「差分」と「復元」が使えます。復元で戻るのは本文だけで、ステージ、承認、ToDo、レビューノートは現在のまま残ります。承認済みのプランの本文が変更されると「承認後に変更あり」と表示され、クリックすると比較できます。',
      },
      {
        'zh-TW': 'App 上鎖：Windows 11 現在可以用 Windows Hello 解鎖，PIN 仍可當備用，忘記 PIN 時可以在通過 Windows Hello 後重設。Windows 10 和 Linux 只能用 PIN 解鎖，「設定 → App Lock」會直接說明。鎖定畫面顯示時，應用程式選單會變灰，只留下隱藏、結束、視窗控制和輸入 PIN 需要的編輯鍵，快捷鍵也碰不到畫面後方的 App；agent、終端機和排程仍照常執行。',
        'en-US': 'App Lock: Windows 11 now unlocks with Windows Hello, with the PIN as the fallback, and a forgotten PIN can be reset after Windows Hello. Windows 10 and Linux unlock with the PIN only, and Settings → App Lock says so. While the lock screen is up, the application menu is greyed out except for Hide, Quit, the window controls and the editing keys the PIN box needs, and shortcuts cannot reach the App behind it. Agents, terminals and schedules keep running.',
        'ja-JP': 'App Lock：Windows 11 で Windows Hello による解除ができるようになりました。PIN は予備として使え、忘れた PIN は Windows Hello のあとでリセットできます。Windows 10 と Linux は PIN でのみ解除し、「設定 → App Lock」にもそう表示されます。ロック画面の表示中は、アプリケーションメニューのうち、隠す、終了、ウィンドウ操作、PIN 入力に必要な編集キー以外はグレーアウトし、ショートカットも背後の App に届きません。agent、ターミナル、スケジュールはそのまま動き続けます。',
      },
      {
        'zh-TW': 'Telegram：用連結代碼不會再直接加入允許名單，還沒獲准的人要先由你在「設定 → 聊天室」核准。Telegram 的共用 ID（例如匿名管理員）一律拒絕，舊的名單列會標上警告，由你決定是否移除。允許名單會顯示每個人怎麼加入、何時加入。分格綁定到發送者還沒獲准的聊天時，聊天裡和「設定 → 聊天室」都會提醒，不再看起來已連線卻只收到配對回覆。',
        'en-US': 'Telegram: redeeming a link code no longer adds someone straight to the allowed list; a new sender waits for your approval in Settings → Channels. Telegram’s shared IDs, such as anonymous admins, are always refused, and an older row holding one gets a warning for you to remove. The allowed list shows how and when each sender was added. A pane bound to a chat whose sender is not allowed now says so, in the chat and in Settings → Channels, instead of looking connected while the chat only gets pairing replies.',
        'ja-JP': 'Telegram：リンクコードを使っても、すぐには許可リストに追加されなくなりました。まだ許可されていない人は、「設定 → チャット連携」であなたの承認を待ちます。匿名管理者などの Telegram の共有 ID は常に拒否され、それを含む既存の行には警告が付くので、削除するかどうかを判断できます。許可リストには、各送信者が追加された方法と日時が表示されます。送信者が許可されていないチャットに pane を紐づけると、接続済みに見えるのにペアリングの返信しか届かない状態にはならず、チャットと「設定 → チャット連携」で知らせます。',
      },
      {
        'zh-TW': '快捷鍵與 Windows：在 Windows 和 Linux 上，開啟 Plans、Git 視窗和 Mini IDE 有能用的預設快捷鍵（Ctrl+Shift+D、Ctrl+Shift+G、Ctrl+Shift+M）。在開著 Defender 的 Windows 11 arm64 電腦上，每次 hook 不再多等約 23 秒。',
        'en-US': 'Shortcuts and Windows: on Windows and Linux, Open Plans, the Git window and the Mini IDE have working default keys (Ctrl+Shift+D, Ctrl+Shift+G and Ctrl+Shift+M). On a Windows 11 arm64 machine with Defender on, a hook run no longer waits about 23 seconds.',
        'ja-JP': 'ショートカットと Windows：Windows と Linux で、プランを開く、Git ウィンドウ、Mini IDE に使える既定のショートカット（Ctrl+Shift+D、Ctrl+Shift+G、Ctrl+Shift+M）が付きました。Defender が有効な Windows 11 arm64 のマシンでは、hook の実行ごとに約 23 秒待たなくなりました。',
      },
    ],
  },
  {
    version: '0.2.34',
    title: {
      'zh-TW': 'App 上鎖遮住畫面保護隱私，Pipeline 可以從 n8n 匯入',
      'en-US': 'App Lock Covers Your Screen, and Pipelines Import from n8n',
      'ja-JP': 'App Lock で画面を隠してプライバシーを守り、パイプラインは n8n からインポート可能に',
    },
    highlights: [
      {
        'zh-TW': 'App 上鎖：「設定 → App Lock」可以用一張鎖定畫面蓋住所有 Navide 視窗，在 Mac 上用 Touch ID 或 4～12 位數 PIN 解鎖。它只遮住畫面、不限制任何功能：agent、終端機、聊天頻道、MCP 工具和排程都照常執行。可以用「立即鎖定」（⌘⌥L）手動上鎖，也可以設定閒置 1～60 分鐘、螢幕鎖定或電腦睡眠時自動上鎖；啟動時上鎖預設關閉。Windows 和 Linux 目前只能用 PIN 解鎖。',
        'en-US': 'App Lock: Settings → App Lock puts a lock screen over every Navide window, unlocked with Touch ID on a Mac or a 4-to-12-digit PIN. It only covers the screen and stops nothing: agents, terminals, chat channels, MCP tools and schedules keep running. Lock with Lock Now (⌘⌥L), or automatically after 1 to 60 idle minutes, when the screen locks or when the computer sleeps; locking at start is off by default. Windows and Linux unlock with the PIN only, for now.',
        'ja-JP': 'App Lock：「設定 → App Lock」で、すべての Navide ウィンドウをロック画面で覆い、Mac では Touch ID または 4〜12 桁の PIN で解除できます。画面を隠すだけで、機能は何も止めません。agent、ターミナル、チャットチャンネル、MCP ツール、スケジュールはそのまま動き続けます。「今すぐロック」（⌘⌥L）で手動でロックできるほか、1〜60 分操作がないとき、画面がロックされたとき、コンピューターがスリープしたときに自動でロックできます。起動時のロックは既定でオフです。Windows と Linux では、今のところ PIN でのみ解除します。',
      },
      {
        'zh-TW': 'Pipeline：「流程管理」新增「從 n8n 匯入」。貼上 n8n 匯出的工作流程或選擇檔案，匯入前會先預覽每個步驟轉成什麼、需要在這台電腦設定哪些憑證；IF、Switch、錯誤輸出、失敗重試和 Execute Workflow 都會轉成對應的分支、錯誤連線、重試和子流程。匯入一律建立新的 Pipeline，原始 JSON 和憑證清單只留在這台電腦。',
        'en-US': 'Pipelines: Pipeline Manager gains Import from n8n. Paste an exported n8n workflow or choose its file and preview, before anything is written, how each step converts and which credentials to set up on this machine. IF, Switch, error outputs, Retry On Fail and Execute Workflow become branches, error links, retries and sub-pipelines. An import always creates a new pipeline, and the source JSON and credential list stay on this machine.',
        'ja-JP': 'パイプライン：「パイプライン管理」に「n8n からインポート」が加わりました。n8n からエクスポートしたワークフローを貼り付けるかファイルを選ぶと、書き込む前に、各ステップが何に変換されるか、このマシンで設定が必要な認証情報は何かをプレビューできます。IF、Switch、エラー出力、Retry On Fail、Execute Workflow は、分岐、エラーリンク、リトライ、サブパイプラインになります。インポートは常に新しいパイプラインを作り、元の JSON と認証情報の一覧はこのマシンにだけ残ります。',
      },
      {
        'zh-TW': 'Pipeline：步驟可以依 agent 的回報走不同分支、失敗時改走錯誤連線、自動重試，也可以呼叫另一個 Pipeline 並等它完成；排程可以啟動 Pipeline。編輯器的工具列整理進「⋯」選單，「重試此步驟」、「從這裡重跑」等收進「復原」選單，停用時會說明原因；錯誤訊息改用介面語言，並有「詳細」按鈕。',
        'en-US': 'Pipelines: a step can take a branch by what its agent reports, follow an error link when it fails, retry on its own, or call another pipeline and wait for it, and a schedule can start a pipeline. The editor’s toolbar moves into a ⋯ menu, Retry This Step, Rerun from Here and the rest sit in one Recover menu that says why an action is off, and errors are in the interface language with a Details button.',
        'ja-JP': 'パイプライン：ステップは agent の報告に応じて分岐し、失敗したときはエラーリンクに進み、自動でリトライし、別のパイプラインを呼び出して終わるのを待てるようになりました。スケジュールからパイプラインを開始することもできます。エディターのツールバーは「⋯」メニューにまとまり、「このステップをリトライ」や「ここから再実行」などは「復旧」メニューに入り、使えないときは理由を表示します。エラーは表示言語で表示され、「詳細」ボタンがあります。',
      },
      {
        'zh-TW': '帳號：agent 用 MCP 開出的 Claude 分格，預設沿用開它的那個分格的帳號，不再一律用目前登入的帳號；agent 也可以指定某個帳號。agent 還可以請求只把某一個分格換到別的帳號（由你在切換對話框確認），並查到每個分格用的是哪個帳號。',
        'en-US': 'Accounts: a Claude pane an agent opens through MCP now runs on the same account as the pane that opened it, instead of always the current login, or on an account the agent names. An agent can also ask to move a single pane to another account, which you confirm in the switch dialog, and see which account each pane runs on.',
        'ja-JP': 'アカウント：agent が MCP で開いた Claude の pane は、常に今のログインを使うのではなく、開いた pane と同じアカウントで動くようになりました。agent がアカウントを指定することもできます。agent は 1 つの pane だけを別のアカウントに移すよう求めることもでき（切り替えダイアログであなたが確認します）、各 pane がどのアカウントで動いているかも確認できます。',
      },
      {
        'zh-TW': '自我優化：面板新增「重複手動的事」和「你的糾正」兩種回顧，以及「回收前回顧」和同一個錯誤短時間大量出現時的「提早執行」（後兩項預設關閉）。被採納的提案會記錄落地方式，7 天後自動檢查有沒有效；程式碼只會以 draft PR 交給你決定。',
        'en-US': 'Self-evolution: the panel adds two retrospectives, Repeated manual work and Your corrections, plus Retrospective at reclaim and Early run when one error bursts (both off by default). Adopted proposals record how they land and are checked for effect after 7 days; code only ever arrives as a draft pull request for you to decide on.',
        'ja-JP': '自己改善：パネルに「繰り返しの手作業」と「あなたの指摘」の 2 つの振り返りと、「回収前の振り返り」、同じエラーが短時間に多発したときの「早めの実行」が加わりました（後の 2 つは既定でオフ）。採用された提案はどう反映するかを記録し、7 日後に効果を自動で確認します。コードは必ず draft pull request として届き、判断はあなたに任されます。',
      },
      {
        'zh-TW': '分格：MCP 伺服器或技能變更後，之前就啟動的分格標題列會顯示「設定已更新」，點一下就能「重建」。後端重新啟動後，除了畫面上的分格，也會接回最多六個在畫面外工作的分格，並在通知裡列出哪些接回了、哪些沒有。',
        'en-US': 'Panes: a pane that started before its MCP servers or skills changed now shows Settings changed in its title bar, with Rebuild one click away. After the backend restarts, up to six panes working off screen come back too, besides the ones on screen, and the announcements list which came back and which did not.',
        'ja-JP': 'pane：MCP サーバーやスキルが変わる前に起動した pane は、タイトルバーに「設定が変更されました」と表示し、クリックひとつで「再構築」できます。バックエンドが再起動したあと、画面上の pane に加えて、画面外で作業していた pane も最大 6 つまで戻り、お知らせにはどれが戻ってどれが戻らなかったかが表示されます。',
      },
      {
        'zh-TW': '安全與頻道：Navide Guard 會用和內建 shell 相同的規則檢查第三方 MCP 的 shell、檔案、登錄檔和結束程序工具，「設定 → MCP」會標示能執行指令的伺服器。在分格裡回答完 Claude 的提問後，Telegram 等聊天不會再多收到一則只有輸入框的假確認訊息。',
        'en-US': 'Security and channels: Navide Guard grades third-party MCP shell, file, registry and process tools by the same rules as the built-in shell, and Settings → MCP marks servers that can run commands. After you answer a Claude question in the pane, Telegram and other chats no longer get a stray confirmation that shows only the input box.',
        'ja-JP': 'セキュリティとチャンネル：Navide Guard は、サードパーティ MCP のシェル、ファイル、レジストリ、プロセス終了のツールを、組み込みのシェルと同じルールで判定します。「設定 → MCP」では、コマンドを実行できるサーバーに印が付きます。pane で Claude の質問に答えたあと、Telegram などのチャットに入力欄だけの確認メッセージが余分に届くことはなくなりました。',
      },
      {
        'zh-TW': '設定：各頁的清單和空白狀態寫法一致，文字最小 12px、鍵盤操作有焦點框，狀態改用文字標示；俄文和德文介面的分格等 Navide 名詞改為譯名。',
        'en-US': 'Settings: lists and empty states read the same on every page, text is at least 12px, keyboard focus is visible and status is spelled out in words; the Russian and German interfaces translate pane and other Navide terms.',
        'ja-JP': '設定：どのページでも一覧と空の状態の書き方がそろい、文字は 12px 以上、キーボード操作ではフォーカス枠が見え、状態は文字で表示されるようになりました。ロシア語とドイツ語の表示では、pane などの Navide の用語を翻訳しました。',
      },
    ],
  },
  {
    version: '0.2.33',
    title: {
      'zh-TW': '從聊天喚醒分格會接回原本的對話，聊天文字支援 11 種語言',
      'en-US': 'Waking a Pane from Chat Brings Back Its Conversation, in All 11 Languages',
      'ja-JP': 'チャットから pane を起こすと元の会話に戻り、チャットの文字は 11 言語に対応',
    },
    highlights: [
      {
        'zh-TW': '頻道：在 Telegram 等聊天軟體喚醒離線的分格時，Navide 會直接把分格開回原本的對話，不再等 30 秒後回報「喚醒失敗」；八個聊天平台都適用。聊天裡的文字（喚醒按鈕與提示、快速選單、檔案通知、Telegram 的指令選單）現在跟著 Navide 的介面語言，11 種語言都有；Prompt 技能和技能的名稱也和設定頁一致。Mattermost 上直接輸入 wake 就能喚醒。',
        'en-US': 'Channels: waking an offline pane from Telegram or another chat app now opens the pane onto its conversation, instead of waiting 30 seconds and answering that the wake failed, on all eight chat platforms. Chat text (the wake button and hint, the quick menu, file notices and Telegram’s command menu) now follows Navide’s interface language, in all 11 languages, and names Prompts and Skills as the Settings pages do. On Mattermost, typing wake wakes the pane.',
        'ja-JP': 'チャンネル：Telegram などのチャットアプリからオフラインの pane を起こすと、30 秒待って「起こせませんでした」と返すのではなく、pane を元の会話のまま開くようになりました。8 つのチャットプラットフォームすべてで同じです。チャットの文字（起こすボタンと案内、クイックメニュー、ファイルのお知らせ、Telegram のコマンドメニュー）は Navide の表示言語に合わせて 11 言語で表示され、プロンプトとスキルの名前も設定ページと同じになりました。Mattermost では wake と入力するだけで起こせます。',
      },
      {
        'zh-TW': '頻道：轉到聊天的權限確認，不會再因為 Claude Code 自動拒絕的倒數秒數而每秒重送一次，導致回覆 yes 也核准不了。Navide Guard 一定會擋下的確認，聊天裡只提供「拒絕」，並說明這個動作要在電腦前允許。',
        'en-US': 'Channels: a permission prompt relayed to chat is no longer sent again every second as Claude Code’s auto-deny countdown ticks, which kept a yes reply from approving it. A prompt Navide Guard will always refuse from chat now offers only 拒絕 (Deny) and says it must be allowed at the computer.',
        'ja-JP': 'チャンネル：チャットに転送した権限の確認が、Claude Code の自動拒否のカウントダウンで毎秒送り直され、yes と返信しても承認できなくなることはなくなりました。Navide Guard が必ず拒否する確認は、チャットでは「拒絕」（拒否）だけを表示し、パソコンで許可する必要があることを伝えます。',
      },
      {
        'zh-TW': '第一次啟動：設定精靈拿掉了「環境」步驟（Homebrew、Node、pnpm、Python、uv），在 Linux 上也能直接進入 App。安裝 CLI 時會先說明並依序裝好它需要的東西。Ollama 的安裝、啟動和選第一個模型移到「設定 → Analyzer」；需要 Node.js 的 MCP 伺服器會標示「需要 Node.js」，並有「安裝 Node.js」按鈕。',
        'en-US': 'First run: the setup wizard no longer has its Environment step (Homebrew, Node, pnpm, Python, uv), so you can open the app on Linux too. Installing a CLI says what it installs first and installs it in order. Installing Ollama, starting it and picking a first model move to Settings → Analyzer, and an MCP server that runs on Node.js is marked Needs Node.js, with an Install Node.js button.',
        'ja-JP': '初回起動：セットアップウィザードから「環境」のステップ（Homebrew、Node、pnpm、Python、uv）をなくし、Linux でもそのままアプリを開けるようになりました。CLI をインストールするときは、先に必要なものを案内して順番にインストールします。Ollama のインストール、起動、最初のモデルの選択は「設定 → Analyzer」に移りました。Node.js で動く MCP サーバーには「Node.js が必要」と表示され、「Node.js をインストール」ボタンがあります。',
      },
      {
        'zh-TW': 'Pipeline：停在閘門等你核准的執行，側欄的執行卡會顯示正在哪個閘門等待，並提供「核准並繼續」和「退回修改」；等待時「下一步」會停用並說明原因。在 Pipeline 編輯器輸入任務，就能按「▶ 執行流程」直接執行；「執行紀錄」對已結束的執行多了「重設」。',
        'en-US': 'Pipelines: a run waiting at a gate for your approval now says so on the sidebar’s run card, naming the gate, with Approve and Continue and Send Back; Next is disabled while it waits and says why. In the pipeline editor, type a task and press ▶ Run Pipeline to run it there, and Executions offers Reset for a finished run.',
        'ja-JP': 'パイプライン：ゲートで承認を待っている実行は、サイドバーの実行カードにどのゲートで待っているかを表示し、「承認して続行」と「差し戻す」を出すようになりました。待っている間は「次へ」が無効になり、理由を表示します。パイプラインエディターでタスクを入力して「▶ パイプラインを実行」を押せばその場で実行でき、「実行履歴」では終わった実行を「リセット」できます。',
      },
      {
        'zh-TW': '帳號：「設定 → CLI 帳號」的第一張卡改名為「原始登入」（你在 Navide 外原本的登入），正在使用的帳號標示「生效中」，「設為預設」改為「切換到此帳號」。原始登入是空的時，不再提供會清掉目前登入的切換按鈕；按「登入」之前會先說明會發生什麼。',
        'en-US': 'Accounts: the first card in Settings → CLI Accounts is now named Original login (the login you had outside Navide), the account in use is marked Active, and Set as Default reads Switch to This Account. While Original login is empty, it no longer offers a switch that would clear your current login, and Sign In says what happens before it goes ahead.',
        'ja-JP': 'アカウント：「設定 → CLI アカウント」の最初のカードは「元のログイン」（Navide の外で使っていたログイン）という名前になり、使用中のアカウントには「有効」と表示され、「既定に設定」は「このアカウントに切り替え」になりました。元のログインが空のときは、今のログインを消してしまう切り替えボタンを表示せず、「ログイン」を押すと先に何が起きるかを説明します。',
      },
      {
        'zh-TW': '檔案選擇器：把 agent 給的位置（例如 app/Services/OrderService.php:137-158）貼進來，現在找得到檔案並開在第 137 行，不再顯示「No files found」。含資料夾的搜尋也找得到，完全符合的排在前面；@file 自動完成也一樣。',
        'en-US': 'File picker: pasting a location an agent gave you, such as app/Services/OrderService.php:137-158, now finds the file and opens it at line 137 instead of showing No files found. A search that includes folders finds the file too, with exact matches first, and so does @file autocomplete.',
        'ja-JP': 'ファイルピッカー：agent が示した場所（app/Services/OrderService.php:137-158 など）を貼り付けると、「No files found」ではなく、ファイルを見つけて 137 行目で開くようになりました。フォルダーを含めて検索しても見つかり、完全に一致するものが先に並びます。@file の補完も同じです。',
      },
    ],
  },
  {
    version: '0.2.32',
    title: {
      'zh-TW': 'MCP 同步只同步安裝內容，Agent 資產的修改都能復原',
      'en-US': 'MCP Sync Carries Only What Is Installed, and Agent Asset Edits Can Be Undone',
      'ja-JP': 'MCP の同期はインストール内容だけ、エージェント資産の変更は元に戻せます',
    },
    highlights: [
      {
        'zh-TW': 'MCP 同步只同步「裝了哪些伺服器」：名稱、連線方式、指令與參數、網址、開關，以及環境變數和 header 的名稱。環境變數和 header 的值不會同步。網址裡的 user:password@ 和 ?api_key=，參數裡的 ghp_… 和 --token 後面的值，會先清空再同步。不是每一種都認得出來，請把金鑰填在環境變數或 header。從別台裝置同步過來的伺服器，只有在指令與參數或網址都沒變時，才會沿用這台電腦自己填過的值；改了要執行的東西，或這台電腦還沒有的值，都會留空，即使你核准了這個變更也一樣，「設定 → MCP」會標「需要設定」並提醒你在這台電腦填入。如果指令、參數或網址有改，這台電腦填過的值不會自動帶入，需要你重新填。只改值不再觸發同步，其他裝置也不會再為此要你核准。舊版已上傳的值仍留在伺服器上，這一版不會刪除；還沒更新的裝置照舊同步，不會收到被清空的設定。',
        'en-US': 'MCP sync now carries only which servers are installed: name, transport, command and arguments, URL, on/off, and the names of environment variables and headers. The values of environment variables and headers are not synced. user:password@ and ?api_key= in a URL, and ghp_… and the value after --token in the arguments, are emptied before syncing. Not every kind is recognized, so put keys in environment variables or headers. A server that arrives from another device keeps the values this machine already has only if it still runs the same command and arguments, or the same URL; if it changed what it runs, or this machine has no value yet, the field is left empty, even after you approve the change, and Settings → MCP marks the server Needs setup and asks you to fill it in here. If the command, arguments or URL changed, the values you entered on this machine are not filled in; you enter them again. Changing only a value no longer syncs or asks for approval on your other devices. Values older versions uploaded stay on the server and are not deleted by this release, and devices not yet updated keep syncing as before, without being sent servers with their values emptied.',
        'ja-JP': 'MCP の同期は「どのサーバーをインストールしているか」だけになりました：名前、接続方式、コマンドと引数、URL、オン／オフ、環境変数とヘッダーの名前です。環境変数とヘッダーの値は同期されません。URL の user:password@ と ?api_key=、引数の ghp_… と --token の後の値は、空にしてから同期します。すべての種類を認識できるわけではないため、キーは環境変数かヘッダーに入力してください。ほかのデバイスから届いたサーバーがこのマシンにすでにある値を使うのは、コマンドと引数、または URL が変わっていない場合だけです。実行するものが変わった場合や、このマシンにまだ値がない場合は、変更を承認しても空欄のままで、「設定 → MCP」に「要設定」と表示され、このマシンで入力するよう案内します。コマンド、引数、URL が変わった場合、このマシンで入力した値は自動では入らないため、もう一度入力してください。値だけを変えても同期されず、ほかのデバイスで承認を求められることもなくなりました。旧バージョンがアップロードした値はサーバーに残り、このリリースでは削除しません。まだ更新していないデバイスはこれまでどおり同期し、値が空になったサーバーを受け取ることはありません。',
      },
      {
        'zh-TW': '「設定 → 帳號」裡的「貼入憑證」已移除：Navide 不再把貼入的憑證（例如 claude setup-token 產生的）交給新開的分格。用過這個功能的裝置，更新時會清除存在本機的憑證、加密它的金鑰，以及舊版從雲端拉下來的副本，並在第一次啟動時通知一次；沒用過的裝置什麼都不會動。新的 Claude 分格改用 Claude 自己的登入，可能是另一個帳號，並扣用那個帳號的額度。已經開著的分格會沿用原本的憑證，直到關閉或重新啟動。',
        'en-US': 'Paste Credential is gone from Settings → Accounts: Navide no longer hands pasted credentials (such as one from claude setup-token) to new panes. On a device that used it, the update erases the stored credentials, the key that encrypted them and the copies older versions pulled from the cloud, and says so once at the first launch; a device that never used it is not touched. New Claude panes now use Claude’s own sign-in, which may be a different account and draws on that account’s quota. Panes already open keep their credential until they are closed or restarted.',
        'ja-JP': '「設定 → アカウント」の「認証情報を貼り付け」を廃止しました。Navide は貼り付けた認証情報（claude setup-token で作ったものなど）を新しい pane に渡さなくなります。この機能を使ったデバイスでは、更新時に保存されていた認証情報、それを暗号化していた鍵、旧バージョンがクラウドから取得したコピーを消去し、初回起動時に一度だけお知らせします。使っていないデバイスには何もしません。新しい Claude pane は Claude 自身のサインインを使うため、別のアカウントになり、そのアカウントの使用量枠が消費されることがあります。すでに開いている pane は、閉じるか再起動するまで元の認証情報を使い続けます。',
      },
      {
        'zh-TW': '「設定 → Agent 資產 → 記憶」：沒存的草稿不會再被默默丟掉，取消、關閉、切到別的檔案或關掉設定之前都會先問你。每次存檔都會把被取代的版本留一份在 Navide 自己的資料夾，按「還原上一版」就能救回來；編輯器新建的檔案也能「復原建立」，移到系統垃圾桶，不會直接刪除。這一頁也開始列出 Claude Code 自己寫的專案自動記憶（MEMORY.md 和各主題檔），可以打開、編輯和還原，並標明是 Claude 寫的、之後可能被它改寫。',
        'en-US': 'Settings → Agent Assets → Memory: an unsaved draft is no longer thrown away without asking; Cancel, closing, opening another file and closing Settings ask first. Each save keeps the version it replaced in Navide’s own folder, and Restore Previous Version brings it back; a file the editor created can be undone with Undo Create, which moves it to the system Trash instead of deleting it. The page now also lists the auto-memory Claude Code writes about the project by itself (MEMORY.md and one file per topic), which you can open, edit and restore; it is marked as written by Claude, which may rewrite it later.',
        'ja-JP': '「設定 → エージェント資産 → メモリ」：保存していない下書きが確認なしに破棄されることはなくなりました。キャンセル、閉じる、別のファイルを開く、設定を閉じる前に確認します。保存するたびに置き換えられた版を Navide 自身のフォルダーに 1 つ残し、「前のバージョンに戻す」で元に戻せます。エディターで新しく作ったファイルは「作成を取り消す」でシステムのゴミ箱に移せ、直接削除はしません。このページには、Claude Code がプロジェクトについて自分で書く自動メモリ（MEMORY.md とトピックごとのファイル）も表示されるようになり、開く・編集する・元に戻すことができます。Claude が書いたもので、後で Claude が書き換えることがあると表示されます。',
      },
      {
        'zh-TW': '「設定 → Agent 資產 → Prompt 技能」：把內容清空不會再把整個 Prompt 技能刪掉（以前連同步的其他電腦也會跟著刪），原本的文字會保留，並提示要刪除請按「刪除」；按「刪除」也會先確認，並說明同步的電腦也會一起移除。Prompt 技能在分格裡啟動循環失敗時，會跳出錯誤通知。',
        'en-US': 'Settings → Agent Assets → Prompts: clearing a prompt’s text no longer deletes the prompt (on your synced machines too); the previous text is kept, with a note to use Delete to remove it. Delete now asks first and says your synced machines will remove it too. When a prompt’s loop fails to start in a pane, an error notice says so.',
        'ja-JP': '「設定 → エージェント資産 → プロンプト」：内容を空にしてもプロンプト自体が削除されることはなくなりました（以前は同期しているほかのマシンでも削除されていました）。元のテキストは残り、削除するには「削除」を使うよう案内します。「削除」も先に確認し、同期しているマシンからも削除されることを伝えます。pane でプロンプトのループを開始できなかったときは、エラーの通知が表示されます。',
      },
      {
        'zh-TW': '「設定 → Agent 資產 → MCP」會遮住更多金鑰：除了看名稱，也會看值。agent 用 mcp_list 讀到的內容，也會遮住認得出來的金鑰。匯入舊版設定包時，只有名稱和連線位置（指令與參數，或網址）都相同的伺服器，才會補回這台電腦的金鑰；同名但指向別處的不會拿到，沒有可補的就留空並列在匯入結果裡。列不出工具的伺服器會顯示原因，不再看起來像是沒有工具。',
        'en-US': 'Settings → Agent Assets → MCP masks more keys: values are checked as well as names. Keys that are recognized are also masked in what agents read through mcp_list. Importing an older settings bundle puts this machine’s secret back only for a server whose name and endpoint (command and arguments, or URL) both match; a same-named server pointing elsewhere no longer gets it, and anything left empty is listed in the import summary. A server whose tools cannot be listed says why instead of looking like it has none.',
        'ja-JP': '「設定 → エージェント資産 → MCP」でマスクするキーが増えました。名前だけでなく値も確認します。agent が mcp_list で読む内容でも、認識できたキーをマスクします。古い設定バンドルをインポートしたとき、このマシンのシークレットを戻すのは、名前と接続先（コマンドと引数、または URL）の両方が一致するサーバーだけです。同じ名前でも別の場所を指すサーバーには戻さず、空欄のままのものはインポート結果に一覧表示します。ツールを一覧できないサーバーは、ツールがないように見えるのではなく、その理由を表示します。',
      },
      {
        'zh-TW': 'Skills：agent 想把技能送到更多 CLI，或打開停用中的共用技能時，要先在主視窗經你核准，和安裝一樣；縮小範圍則照舊直接生效。Navide 也內建了一個教 agent 寫 Navide 外掛的技能（navide:plugin-authoring），同樣要你核准才會安裝。技能接到分格失敗時，分格啟動時會印出來，不再只寫進紀錄。',
        'en-US': 'Skills: when an agent asks to deliver a skill to more CLIs, or to turn a disabled shared skill on, you now approve it in the main window, as with an install; narrowing still applies at once. Navide also ships a skill that teaches an agent to write Navide plugins (navide:plugin-authoring), installed only once you approve it. When wiring skills into a pane fails, the pane prints it at startup instead of only logging it.',
        'ja-JP': 'Skills：agent がスキルを配信する CLI を増やしたり、無効になっている共有スキルをオンにしたりするときは、インストールと同じようにメインウィンドウでの承認が必要になりました。範囲を狭める変更はこれまでどおりすぐに反映されます。agent に Navide プラグインの作り方を教えるスキル（navide:plugin-authoring）も同梱しました。承認したときだけインストールされます。pane へのスキルの接続に失敗したときは、ログに書くだけでなく pane の起動時に表示します。',
      },
      {
        'zh-TW': '「設定 → Agent 資產 → 擴充」開始列出 Gemini CLI 的擴充和 hooks。讀不到某個 CLI 的開關設定檔時，會顯示「狀態不明」和原因，不再一律顯示成已啟用。Agent 資產各頁的名稱也統一成設定側欄上的名字；以前指向「擴充」的 Navide 外掛提示，改成指向「設定 → Navide 外掛」。',
        'en-US': 'Settings → Agent Assets → Extensions now lists Gemini CLI’s extensions and hooks. When a CLI’s on/off settings file cannot be read, its entries show State unknown with the reason instead of all showing as on. Agent Assets pages are now named everywhere as in the Settings sidebar, and messages about Navide plugins that pointed to Extensions now point to Settings → Navide Plugins.',
        'ja-JP': '「設定 → エージェント資産 → 拡張機能」に Gemini CLI の拡張機能と hooks が表示されるようになりました。CLI のオン／オフの設定ファイルを読めないときは、すべてオンと表示するのではなく、「状態不明」と理由を表示します。エージェント資産の各ページの名前は、どこでも設定のサイドバーと同じになりました。Navide プラグインについて「拡張機能」を案内していたメッセージは、「設定 → Navide プラグイン」を案内します。',
      },
      {
        'zh-TW': 'Navide 外掛：在開發者模式重新載入資料夾時，新版本要先準備好才會換下正在跑的版本；新版本有問題就保留舊版本，卡片上會說明原因。第三方外掛在視窗關掉後仍在背景執行的 AI CLI，會列在「設定 → Navide 外掛」該外掛的卡片上，每一個都可以按「結束」；這些 session 也改成依外掛版本分開保存。',
        'en-US': 'Navide plugins: reloading a Developer Mode folder now readies the new version before the running one is unloaded; if the new version is broken, the running one stays and its card says why. AI CLI sessions a third-party plugin keeps running in the background after its window closes are listed on that plugin’s card in Settings → Navide Plugins, each with an End button, and they are now stored separately for each plugin version.',
        'ja-JP': 'Navide プラグイン：開発者モードでフォルダーを再読み込みするとき、新しいバージョンの準備ができてから実行中のバージョンを入れ替えるようになりました。新しいバージョンに問題があれば実行中のバージョンを残し、カードに理由を表示します。サードパーティ製プラグインがウィンドウを閉じた後もバックグラウンドで動かしている AI CLI は、「設定 → Navide プラグイン」のそのプラグインのカードに一覧表示され、それぞれ「終了」できます。これらの session はプラグインのバージョンごとに分けて保存されるようになりました。',
      },
      {
        'zh-TW': 'Navide 外掛：0.2.31 以前安裝的第三方外掛，原生後端啟動前不會再每次都問；在詢問對話框按「不允許」會記住，不再每次啟動都跳出來。工具很多的外掛，詢問對話框不會再高過螢幕、按不到按鈕。開發者模式提醒按「知道了」之後，所有工作區視窗都會關掉。關閉第三方原生後端時如果設定存不下來，會自動重試，仍失敗就在開關下方一直顯示提示和「再試一次」。開發者資料夾的卡片會說明：改資料夾裡的檔案（包括原生後端程式）不會再問你，改宣告的權限或後端才會。從檔案安裝核准失敗時，如果檔案仍然備妥，可以直接再核准一次，不必重選檔案。視窗少了原生後端、安裝核准失敗、更新時宣告的檔案範圍，這些提示都改得更清楚。',
        'en-US': 'Navide plugins: a third-party plugin installed before 0.2.31 no longer asks at every start before its native backend runs, and answering Don’t allow in that dialog is remembered instead of coming back at every launch. For a plugin with many tools, the dialog no longer grows taller than the screen and hides its buttons. Got It on the Developer Mode reminder closes it in every workspace window. If turning third-party native backends off cannot be saved, Navide retries, and if it still fails, a notice stays under the switch with Try Again. A developer folder’s card says that changing the folder’s files, its native backend program included, does not ask again, while changing its declared permissions or backend does. When approving an install from a file fails and the file is still ready, you can approve it again without choosing the file again. The messages for a window without its native backend, a failed install approval and a declared file scope in an update are clearer.',
        'ja-JP': 'Navide プラグイン：0.2.31 より前にインストールしたサードパーティ製プラグインが、ネイティブバックエンドの起動前に毎回確認することはなくなりました。確認のダイアログで「許可しない」を選ぶと記憶され、起動のたびに表示されることもなくなりました。ツールが多いプラグインでも、ダイアログが画面より高くなってボタンが押せなくなることはありません。開発者モードのお知らせで「了解」を押すと、すべてのワークスペースのウィンドウで閉じます。サードパーティのネイティブバックエンドをオフにした設定を保存できなかったときは自動で再試行し、それでも失敗した場合はスイッチの下にお知らせと「もう一度試す」を表示し続けます。開発者フォルダーのカードには、フォルダー内のファイル（ネイティブバックエンドのプログラムを含む）を変更しても再確認されず、宣言した権限やバックエンドを変更したときは再確認されることが表示されます。ファイルからのインストールの承認に失敗しても、ファイルがまだ準備できていれば、ファイルを選び直さずにもう一度承認できます。ネイティブバックエンドなしで開いたウィンドウ、インストールの承認の失敗、更新で宣言されたファイルの範囲についてのメッセージがわかりやすくなりました。',
      },
      {
        'zh-TW': 'Plans 視窗：計畫文件不會再被擠成一條窄欄、旁邊空出一大塊。收起來的 AI CLI 側欄現在只佔它自己的寬度，寬度也和 Git 視窗分開記。',
        'en-US': 'Plans window: plan documents are no longer squeezed into a narrow column beside a blank strip. The AI CLI side panel now takes only its own width when collapsed, and its width is remembered separately from the Git window’s.',
        'ja-JP': 'Plans ウィンドウ：プランのドキュメントが細い列に押し込まれ、横に大きな空白ができることはなくなりました。折りたたんだ AI CLI のサイドパネルは自分の幅だけを使い、幅は Git ウィンドウとは別に記憶します。',
      },
      {
        'zh-TW': '帳號：在關閉「跟隨帳號切換」的 Claude 分格上選別的帳號，現在只會移動這個分格：它會在那個帳號裡重新開啟並接續原本的對話，預設帳號和其他分格都不受影響。開著「跟隨」時照舊。',
        'en-US': 'Accounts: on a Claude pane with Follow account switch off, choosing another account in its menu now moves only that pane: it reopens in that account with its conversation resumed, and the default account and every other pane stay as they are. With Follow on, nothing changes.',
        'ja-JP': 'アカウント：「アカウント切り替えに追従」をオフにした Claude pane でメニューから別のアカウントを選ぶと、その pane だけが移るようになりました。そのアカウントで開き直し、会話を再開します。既定のアカウントとほかの pane はそのままです。「追従」がオンのときは変わりません。',
      },
      {
        'zh-TW': '更穩定：Git 面板和 issue 檢視執行的指令逾時時，連同它啟動的所有程式都會一起結束（macOS、Linux 和 Windows），不再留下佔住 Git 的程式。同步過來、等待核准的大型技能，不會再一直卡在「等待空間下載檔案」。',
        'en-US': 'Steadier: when a command the Git panel or the issue views run times out, everything it started ends with it, on macOS, Linux and Windows, instead of leaving a program behind that keeps Git busy. A synced large skill waiting for approval no longer stays stuck at waiting for space to download its files.',
        'ja-JP': '安定性の向上：Git パネルや issue の表示が実行したコマンドがタイムアウトしたとき、そのコマンドが起動したプログラムもすべて一緒に終了するようになりました（macOS、Linux、Windows）。Git を使ったまま残るプログラムはなくなります。同期された大きなスキルが承認を待っている間、「ファイルをダウンロードする空き容量を待っています」のまま止まることもなくなりました。',
      },
    ],
  },
  {
    version: '0.2.31',
    title: {
      'zh-TW': 'Linux 不再越用越慢：修正後端記憶體每分鐘增加約 90 MB',
      'en-US': 'Linux No Longer Slows Down Over Time: Backend Memory Growth of About 90 MB a Minute Fixed',
      'ja-JP': 'Linux で使うほど重くなる問題を修正：バックエンドのメモリが毎分約 90 MB 増える不具合',
    },
    highlights: [
      {
        'zh-TW': 'Linux：開啟分格之後，後端記憶體不再每分鐘增加約 90 MB，event loop 不再越卡越久，分格的輸入和捲動也不再延遲。原因是 Git 監看器連 inotify 的「讀取」事件也會反應，agent 在工作區每讀一個檔案就多排一批事件；現在只對檔案新增、刪除、修改和搬移反應，一連串變更也只喚醒 event loop 一次。macOS 和 Windows 不受影響。感謝 @emissionspectrum-creator 在 #622 回報。',
        'en-US': 'Linux: once a pane is open, the backend\'s memory no longer grows by about 90 MB a minute, the event loop no longer stalls for longer and longer, and pane input and scrolling no longer lag. The Git watcher reacted to inotify\'s read events, so every file an agent read in the workspace queued more events; it now reacts only to files being created, deleted, modified or moved, and a burst of changes wakes the event loop once. macOS and Windows were not affected. Thanks to @emissionspectrum-creator for reporting it in #622.',
        'ja-JP': 'Linux：pane を開いた後、バックエンドのメモリが毎分約 90 MB ずつ増えることはなくなり、event loop の停止がだんだん長くなることも、pane の入力やスクロールが遅れることもなくなりました。原因は Git の監視が inotify の「読み取り」イベントにも反応していたことで、agent がワークスペースのファイルを読むたびにイベントが溜まっていました。現在はファイルの作成・削除・変更・移動にだけ反応し、まとまった変更でも event loop を起こすのは 1 回だけです。macOS と Windows には影響ありません。#622 で報告してくださった @emissionspectrum-creator さんに感謝します。',
      },
      {
        'zh-TW': '「設定 → Navide 外掛」分成四個子頁，列在側欄的「Navide 外掛」底下：Navide 外掛、執行政策、開發者與原生程式碼、揭露總覽。不用打開子頁也看得到狀態：執行政策頁有警告時，側欄那一列會顯示 ⚠；開發者模式或任何原生後端開關開著時，「開發者與原生程式碼」會顯示「已開啟」。視窗寬度在 720px 以下時，改用頁面上方的分頁列切換。每個外掛的列不用點開就看得到風險等級和「⚠ N」。揭露的文字沒有更動。',
        'en-US': 'Settings → Navide Plugins is split into four pages, listed in the sidebar under Navide Plugins: Navide plugins, Execution Policy, Developer and native code, and Disclosure overview. You can see their state without opening them: Execution Policy shows ⚠ in the sidebar while that page shows a warning, and Developer and native code shows On while Developer Mode or any native-backend switch is on. At 720px wide or less, a tab strip at the top of the page switches between them. Each plugin row shows its risk level and ⚠ N without a click. Disclosure text is unchanged.',
        'ja-JP': '「設定 → Navide プラグイン」を 4 つのページに分け、サイドバーの「Navide プラグイン」の下に並べました：Navide プラグイン、実行ポリシー、開発者とネイティブコード、開示の一覧。ページを開かなくても状態がわかります：実行ポリシーのページに警告があるときはサイドバーの行に ⚠ が、開発者モードやネイティブバックエンドのスイッチがどれかオンのときは「開発者とネイティブコード」に「オン」が表示されます。ウィンドウの幅が 720px 以下のときは、ページ上部のタブで切り替えます。各プラグインの行には、クリックしなくてもリスクレベルと「⚠ N」が表示されます。開示の文言は変わっていません。',
      },
      {
        'zh-TW': '安裝了會在主畫面加入 view 的外掛之後，主畫面不會再被整個蓋住，點擊也不會穿透到底下的終端機：外掛的畫面變成舞台上的一個分頁，排在既有分頁後面，標籤是 view 的標題，前面有 Navide 畫的 ◇ 標記；滑鼠移上去會顯示外掛 ID、發行者和來源。安裝時不會自動切過去，點回其他分頁、按「+」或從側欄打開分格，就會回到分格格線。這是 0.1.93 起就有的問題，內建外掛都沒有用到這個位置。',
        'en-US': 'Installing a plugin that adds a view to the main area no longer covers the whole stage, and clicks no longer fall through to the terminals underneath: the plugin\'s view is now a stage tab after the existing tabs, labelled with the view\'s title and marked ◇ by Navide; hover it for the plugin\'s id, publisher and source. Installing it does not switch to it, and picking another tab, pressing + or opening a pane from the sidebar brings the pane grid back. This had been the case since 0.1.93; no bundled plugin uses that area.',
        'ja-JP': 'メイン領域に view を追加するプラグインをインストールしても、ステージ全体が覆われることはなくなり、クリックが下のターミナルに抜けることもなくなりました：プラグインの画面はステージのタブの 1 つになり、既存のタブの後ろに view のタイトルで表示され、Navide が付ける ◇ マークが付きます。ポインターを合わせるとプラグインの ID、発行者、ソースが表示されます。インストールしても自動では切り替わらず、ほかのタブを選ぶか、「+」を押すか、サイドバーから pane を開くと pane のグリッドに戻ります。0.1.93 から続いていた問題で、同梱のプラグインはこの領域を使っていません。',
      },
      {
        'zh-TW': '外掛的原生後端被拒絕或無法啟動時，外掛的視窗仍然會開啟，只是需要後端的功能不能用。開啟時會跳出通知說明原因，並指向「設定 → Navide 外掛 → 開發者與原生程式碼」；在那裡允許之後，要把已經開著的視窗關掉再開，才會接上後端。',
        'en-US': 'A plugin window now opens even when its native backend is refused or cannot start; the parts that need the backend do not work. A notice says why and points to Settings → Navide Plugins → Developer and native code. After you allow the backend there, close the open window and open it again to connect it.',
        'ja-JP': 'プラグインのネイティブバックエンドが拒否されたり起動できなかったりしても、プラグインのウィンドウは開くようになりました。バックエンドが必要な機能は使えません。開くときに理由を示す通知が表示され、「設定 → Navide プラグイン → 開発者とネイティブコード」へ案内します。そこで許可した後は、開いているウィンドウを閉じて開き直すとバックエンドにつながります。',
      },
      {
        'zh-TW': '安裝第三方外掛就等於允許它的原生後端執行：安裝對話框會說明這一點，之後只有程式或權限改變時才會再問你。0.2.30 以前裝的套件，以及沒有經過安裝對話框的版本（例如 agent 發起的更新或回滾），第一次執行前會先問一次。這個開關現在預設開啟：如果你在 0.2.30 從沒改過原生後端的設定（例如切換這個開關，或允許、停用原生後端），開關現在是開著的；你之前儲存過的值會保留，存成關閉的就維持關閉。原生後端只在作業系統的沙盒裡執行，本身不能連網（macOS 用 Seatbelt、Linux 用 bubblewrap）；沒有沙盒的地方一律不執行，目前包括 Windows。你可以在「設定 → Navide 外掛 → 開發者與原生程式碼」關閉。',
        'en-US': 'Installing a third-party plugin now allows its native backend to run: the install dialog says so, and Navide asks again only when the program or its permissions change. Packages installed before 0.2.31, and versions no install dialog showed (such as an update or rollback an agent started), are asked once before they first run. The switch is now on by default: if you never changed native-backend settings in 0.2.30 (for example the switch itself, or allowing or disabling a native backend), the switch is now on; a value you saved earlier is kept, so a switch you saved as off stays off. Native backends run only inside an operating-system sandbox with no network of their own (Seatbelt on macOS, bubblewrap on Linux), and do not run where there is no sandbox, including Windows for now. You can turn them off in Settings → Navide Plugins → Developer and native code.',
        'ja-JP': 'サードパーティ製プラグインをインストールすると、そのネイティブバックエンドの実行を許可したことになります。インストールのダイアログにそう表示され、その後はプログラムや権限が変わったときだけ改めて確認します。0.2.30 以前にインストールしたパッケージと、インストールのダイアログを通っていないバージョン（agent が始めた更新やロールバックなど）は、初めて実行する前に一度確認します。このスイッチは既定でオンになりました。0.2.30 でネイティブバックエンドの設定（このスイッチの切り替えや、ネイティブバックエンドの許可・無効化など）を一度も変更していない場合、スイッチは現在オンです。以前に保存した値は保たれ、オフで保存したものはオフのままです。ネイティブバックエンドは OS のサンドボックス内でだけ動き、それ自体はネットワークに接続できません（macOS は Seatbelt、Linux は bubblewrap）。サンドボックスがない環境では動かず、現在は Windows も含まれます。「設定 → Navide プラグイン → 開発者とネイティブコード」でオフにできます。',
      },
      {
        'zh-TW': '外掛現在可以申請讀取同一個工作區的 agent 資訊（分格清單、哪個分格開了哪個、不含內容的訊息傳送紀錄、session 清單），這是中風險權限；訊息內容要另外申請高風險權限，安裝時會再確認一次，而且 agent 要讀到訊息內容，執行政策必須明確寫入。對話紀錄、帳號和額度資料都不開放。內建外掛都沒有申請這兩種權限。',
        'en-US': 'Plugins can now ask to read agent information in their own workspace (the pane list, which pane opened which, message delivery records without their text, and the session list), a medium-risk permission. Message text needs a separate high-risk permission, confirmed a second time at install, and an agent gets it only from an Execution Policy that names it. Conversation transcripts, account and quota data are never available. None of the bundled plugins asks for either.',
        'ja-JP': 'プラグインが、同じワークスペースの agent の情報（pane の一覧、どの pane がどの pane を開いたか、本文を含まないメッセージの配信記録、session の一覧）の読み取りを申請できるようになりました。これは中リスクの権限です。メッセージの本文には別の高リスクの権限が必要で、インストール時にもう一度確認され、agent が本文を読めるのは実行ポリシーに明記されている場合だけです。会話の記録、アカウントや使用量のデータは公開されません。同梱のプラグインはどちらも申請していません。',
      },
      {
        'zh-TW': '因為電腦時鐘不準而無法檢查 Registry 外掛時，訊息會說明時鐘似乎慢了或快了，請你改正日期與時間後再試。已安裝的外掛因此停止時，「設定 → Navide 外掛」的「Navide 外掛」頁會顯示橫幅說明，Navide 會在 15 分鐘內及啟動時再檢查一次。',
        'en-US': 'When a Registry plugin cannot be checked because this computer\'s clock is off, the message now says the clock appears to be behind or ahead, and to correct the date and time and try again. An installed plugin stopped for this reason shows a banner on the Navide plugins page of Settings → Navide Plugins; Navide checks again within 15 minutes and when it starts.',
        'ja-JP': 'コンピューターの時計がずれているために Registry のプラグインを確認できないとき、時計が遅れているか進んでいるようだと伝え、日付と時刻を直してからやり直すよう案内するようになりました。インストール済みのプラグインがこの理由で停止した場合は「設定 → Navide プラグイン」の「Navide プラグイン」ページにバナーが表示され、Navide は 15 分以内と起動時にもう一度確認します。',
      },
      {
        'zh-TW': '標題列和側欄裡沒有圖示的外掛按鈕，不再全都顯示同一個 ◇，而是顯示外掛標題的第一個字；Mini-IDE 也有了自己的圖示。這些按鈕的提示會寫出是哪個外掛：它的 id、發佈者（或「自稱」）和來源。',
        'en-US': 'Plugin buttons without an icon in the title bar and the sidebar no longer all show the same ◇; they show the first character of the plugin\'s title, and Mini-IDE has its own icon. Their tooltip says which plugin it is: its id, its publisher (or "Self-declared") and its source.',
        'ja-JP': 'タイトルバーとサイドバーにあるアイコンのないプラグインのボタンは、すべて同じ ◇ ではなく、プラグインのタイトルの最初の 1 文字を表示するようになりました。Mini-IDE には専用のアイコンが付きました。これらのボタンのツールチップには、どのプラグインか（id、発行者または「自称」、ソース）が表示されます。',
      },
      {
        'zh-TW': '用 Anthropic 自動產生 commit 訊息不再每次都失敗。',
        'en-US': 'Generating a commit message with Anthropic no longer fails every time.',
        'ja-JP': 'Anthropic での commit メッセージの自動生成が、毎回失敗することはなくなりました。',
      },
      {
        'zh-TW': 'Navide 不會把你 CLI 帳號的憑證與金鑰集中保存在雲端，以後也不會：CLI 帳號的憑證與金鑰只存在你的電腦上。0.2.28 起，同步設定已移除「Credentials 與金鑰」選項；這個選項在介面上一直是停用的，從來無法開啟。從 0.2.32 起，MCP 同步不再送出環境變數和 header 的值。較早的版本曾把環境變數和標頭裡的值加密後同步。如果你當時開過 MCP 同步，建議更換那些金鑰。MCP 同步可隨時在「設定 → Navide Cloud → 同步 → MCP」關閉。',
        'en-US': 'Navide does not store your CLI account credentials and keys centrally in the cloud, and it never will: your CLI account credentials and keys live only on your own machine. Since 0.2.28 the "Credentials & keys" option is gone from the sync settings; it was always disabled in the interface and could never be turned on. From 0.2.32, MCP sync no longer sends the values of environment variables and headers. Earlier versions encrypted the values in environment variables and headers and synced them. If you had MCP sync on at that time, we suggest replacing those keys. You can turn MCP sync off at any time in Settings → Navide Cloud → Sync → MCP.',
        'ja-JP': 'Navide は CLI アカウントの認証情報やキーをクラウドにまとめて保存せず、今後も保存しません。CLI アカウントの認証情報とキーは、お使いのコンピューターにのみ保存されます。0.2.28 以降、同期設定から「認証情報とキー」の項目は削除されています。この項目は画面上で常に無効になっていて、オンにすることはできませんでした。0.2.32 からは、MCP の同期で環境変数とヘッダーの値を送信しません。それより前のバージョンでは、環境変数とヘッダーの値を暗号化して同期していました。当時 MCP の同期をオンにしていた場合は、それらのキーを新しいものに替えることをおすすめします。MCP の同期は「設定 → Navide Cloud → 同期 → MCP」でいつでもオフにできます。',
      },
    ],
    note: {
      'zh-TW': '完整說明：https://navide.dev/posts/credentials-stay-on-your-machine-zh-hant/',
      'en-US': 'Full announcement: https://navide.dev/posts/credentials-stay-on-your-machine/',
      'ja-JP': '詳しいお知らせ：https://navide.dev/posts/credentials-stay-on-your-machine-ja/',
    },
  },
  {
    version: '0.2.30',
    title: {
      'zh-TW': '「Navide 外掛」設定頁改版：風險和警告直接標在清單上，Pipeline 也不再默默卡住',
      'en-US': 'A Reworked Navide Plugins Page With Risk and Warnings Marked in the List, and Pipelines That No Longer Stall Silently',
      'ja-JP': '「Navide プラグイン」設定ページを刷新：リスクと警告を一覧に表示し、Pipeline も黙って止まらなくなりました',
    },
    highlights: [
      {
        'zh-TW': '「設定 → Navide 外掛」改版。頁面先顯示目前生效的執行政策摘要（來源和模式），按「編輯政策」展開編輯器；有 Repository 建議時，摘要會標「不受信任」並列出它的模式。有需要你處理的事時，編輯器會自動展開而且收不起來，包括兩種高風險警告：你正在設定的政策是高風險，或有效的 Repository 建議是高風險。內建和已安裝的外掛合成一份清單，旁邊顯示選中外掛的詳細資料。已安裝外掛的列會同時顯示「已停用」和風險等級（中以上），不是從 Navide Marketplace 安裝的（Testplace 或預先發行版、本機檔案、開發者資料夾）會有來源圖示；每一列有警告時都會顯示「⚠ N」，N 是詳細資料裡的警告數。滑鼠移到標記、圖示或被截斷的名稱上會顯示完整文字；警告的完整內容要選中外掛後在詳細資料裡看。揭露總覽裡，每個外掛的風險等級、來源和「掃描到但未宣告」標示一直顯示，完整的揭露卡在下方展開，內容沒有刪減。',
        'en-US': 'Settings → Navide Plugins is reworked. The page opens on a summary of the execution policy in effect (its source and Mode), and Edit Policy opens the editor; a repository recommendation is shown there as Untrusted, with its mode. While something needs your attention, the editor opens by itself and cannot be collapsed; that includes both high-risk warnings, for a high-risk policy you are setting and for a valid high-risk repository recommendation. Bundled and installed plugins share one list, with the selected plugin\'s details beside it. An installed plugin\'s row shows Disabled together with its risk level (Medium and above), and an icon when it did not come from the Navide Marketplace (Testplace or pre-release, a local file, a developer folder). Any row with warnings shows ⚠ N, N being the number of warnings in its details. Hover a marker, an icon or a cut-off name to read it in full; the warnings themselves are in the details once you select the plugin. In the Disclosure overview, each plugin\'s risk level, source and any "Found by the scan but not declared" flag stay in view, and the full Disclosure opens below them, unshortened.',
        'ja-JP': '「設定 → Navide プラグイン」を刷新しました。ページの最初に現在有効な実行ポリシーの概要（ソースとモード）を表示し、「ポリシーを編集」でエディターを開きます。リポジトリの推奨設定がある場合は、概要に「未信頼」と表示し、そのモードも示します。対応が必要なことがあるときは、エディターが自動で開き、閉じることはできません。2 つの高リスク警告（設定中のポリシーが高リスクの場合と、有効なリポジトリの推奨設定が高リスクの場合）もこれに含まれます。同梱とインストール済みのプラグインは 1 つの一覧にまとまり、その横に選択したプラグインの詳細を表示します。インストール済みのプラグインの行には「無効」とリスクレベル（中以上）が並んで表示され、Navide Marketplace 以外から入れたもの（Testplace またはプレリリース、ローカルファイル、開発者フォルダー）にはソースのアイコンが付きます。警告がある行には「⚠ N」が表示され、N は詳細にある警告の数です。マークやアイコン、途中で切れた名前にポインターを合わせると全文が表示されます。警告の全文は、プラグインを選択して詳細で確認できます。開示の一覧では、各プラグインのリスクレベル、ソース、「スキャンで見つかったが宣言されていないもの」の表示が常に見え、完全な開示はその下で開けます。内容は省略していません。',
      },
      {
        'zh-TW': '「設定 → Navide 外掛」又可以捲動了，執行政策、外掛清單和揭露總覽也不會再被擠成三欄窄條。這是 0.2.27 起的問題。',
        'en-US': 'Settings → Navide Plugins scrolls again, and its execution policy, plugin list and Disclosure overview are no longer squeezed into three narrow columns. This had been broken since 0.2.27.',
        'ja-JP': '「設定 → Navide プラグイン」が再びスクロールできるようになり、実行ポリシー、プラグイン一覧、開示の一覧が 3 列の細い枠に押し込まれることもなくなりました。0.2.27 から続いていた問題です。',
      },
      {
        'zh-TW': 'Pipeline 的 Manager 模式不會再因為 Manager 沒有印出 ---MANAGER-READY--- 而默默卡住：Navide 會先提醒它一次；如果它閒置 180 秒、而且有 worker 的訊息在等它，Navide 會告訴它這是逾時後的替代處理，並把等著的訊息交給它。執行紀錄會記下這件事。',
        'en-US': 'A Manager-mode pipeline stage no longer stalls silently when its Manager never prints ---MANAGER-READY---: Navide reminds it once, and if it then sits idle for 180 seconds while workers\' messages wait for it, tells it this is a timeout fallback and hands it those messages. The run log records the fallback.',
        'ja-JP': 'Pipeline の Manager モードで、Manager が ---MANAGER-READY--- を出力しないまま黙って止まることはなくなりました：Navide はまず一度だけ促し、その後 180 秒アイドルのままで worker のメッセージが待っている場合は、タイムアウト時の代替処理であることを伝えて、待っていたメッセージを渡します。実行ログにも記録されます。',
      },
      {
        'zh-TW': 'Pipeline 某個 slot 的 role 提示沒有送到 agent 時，run 會明確失敗，不再在沒有 role 的情況下照樣開工：節點會顯示「role prompt never reached the agent」，錯誤通知會指出是哪個階段和 slot，分格會保留，之後可以接續執行。',
        'en-US': 'When a pipeline slot\'s role prompt never reaches its agent, the run now fails with the reason instead of starting the slot without its role: the node shows "role prompt never reached the agent", an error toast names the stage and slot, and the panes stay open so the run can be resumed.',
        'ja-JP': 'Pipeline の slot の role プロンプトが agent に届かなかった場合、role なしのまま作業を始めることはなくなり、run は理由を示して失敗します：ノードに「role prompt never reached the agent」と表示され、エラー通知がどのステージのどの slot かを示し、pane はそのまま残るので run を再開できます。',
      },
      {
        'zh-TW': '本機（stdio）MCP 伺服器在啟動途中結束或連線出錯時，「設定 → MCP」會說出真正的原因（例如伺服器的結束代碼，或連線失敗的錯誤），不再當成啟動被取消，也不會顯示錯誤的結束代碼。',
        'en-US': 'When a local (stdio) MCP server exits or its connection fails partway through starting, Settings → MCP gives the real reason (the server\'s exit code, or the connection error) instead of calling it a cancelled start or showing the wrong exit code.',
        'ja-JP': 'ローカル（stdio）の MCP サーバーが起動の途中で終了したり接続に失敗したりした場合、「設定 → MCP」は本当の理由（サーバーの終了コードや接続エラー）を表示し、起動がキャンセルされたと扱ったり、誤った終了コードを表示したりすることはなくなりました。',
      },
      {
        'zh-TW': '更穩定：關掉的分格不會在下次還原專案時又冒出來；Navide 內建的 Plan MCP 服務在內部中斷後會正常重新開始；同時更改版面、主題或語言時，不會蓋掉剛存好的其他變更。',
        'en-US': 'Steadier: a closed pane no longer comes back the next time the project is restored, Navide\'s built-in Plan MCP service starts again cleanly after an internal interruption, and changing the layout, theme or language no longer overwrites another change saved at the same moment.',
        'ja-JP': '安定性の向上：閉じた pane が次にプロジェクトを復元したときに戻ってくることはなくなりました。Navide 内蔵の Plan MCP サービスは内部で中断しても正常に再開し、レイアウト・テーマ・言語の変更が同じタイミングで保存された別の変更を上書きすることもなくなりました。',
      },
      {
        'zh-TW': '安全更新：Electron 升級到 44.9.1，修補安全公告 GHSA-jr5w-w6x2-84p9，不再信任已遭入侵的 eMudhra 中繼憑證。這個版本內建的 Node.js 仍是 24.22.0，還不含 Node.js 官方 10 月 21 日的安全修補（24.x 線修補在 24.22.1）；Electron 推出內含這批修補的版本後，我們會在新版跟上。',
        'en-US': 'Security: Electron is updated to 44.9.1 for advisory GHSA-jr5w-w6x2-84p9; it stops trusting the compromised eMudhra intermediate certificates. Its built-in Node.js is still 24.22.0, without the Node.js security fixes of October 21 (24.22.1 on the 24 line); we will follow in a new Navide release once Electron ships a version that includes them.',
        'ja-JP': 'セキュリティ更新：Electron を 44.9.1 に更新し、アドバイザリ GHSA-jr5w-w6x2-84p9 に対応しました。侵害された eMudhra の中間証明書を信頼しなくなります。内蔵の Node.js は 24.22.0 のままで、Node.js が 10 月 21 日に公開したセキュリティ修正（24 系では 24.22.1）はまだ含まれていません。Electron がこの修正を含むバージョンを公開したら、Navide の新しいバージョンで対応します。',
      },
    ],
  },
  {
    version: '0.2.29',
    title: {
      'zh-TW': 'Navide 會說六種新語言：德、西、法、葡、俄、越文介面（Beta）',
      'en-US': 'Navide Speaks Six More Languages: German, Spanish, French, Brazilian Portuguese, Russian and Vietnamese (Beta)',
      'ja-JP': 'Navide が 6 つの新しい言語に対応：ドイツ語・スペイン語・フランス語・ポルトガル語（ブラジル）・ロシア語・ベトナム語（ベータ）',
    },
    highlights: [
      {
        'zh-TW': '10 月 22 日我們把 Navide 伺服器（server.navide.dev）的 Node.js 從 22.23.3 升到 22.23.4。Node.js 官方 10 月 21 日的安全更新修補了 10 個漏洞，其中 7 個影響伺服器使用的 Node.js 22，包括 3 個高風險：TLS 憑證主機名稱驗證可被繞過（CVE-2026-106069）、Brotli 解碼越界寫入可能導致遠端執行程式碼（CVE-2026-111497），以及 dns.resolve 處理含 NUL 字元的名稱時會截斷（CVE-2026-105482）。伺服器的程式碼與資料都沒有變動，你不需要做任何事。',
        'en-US': 'On October 22 we upgraded Node.js on the Navide server (server.navide.dev) from 22.23.3 to 22.23.4. The Node.js security release of October 21 fixes 10 vulnerabilities, 7 of which affect Node.js 22, the line the server runs. Three are rated high: a bypass of TLS certificate hostname verification (CVE-2026-106069), an out-of-bounds write in Brotli decoding that could allow remote code execution (CVE-2026-111497), and truncation in dns.resolve of names containing a NUL character (CVE-2026-105482). The server\'s code and data are unchanged, and you do not need to do anything.',
        'ja-JP': '10 月 22 日、Navide サーバー（server.navide.dev）の Node.js を 22.23.3 から 22.23.4 に更新しました。Node.js が 10 月 21 日に公開したセキュリティリリースは 10 件の脆弱性を修正しており、そのうち 7 件がサーバーで使っている Node.js 22 に影響します。高リスクは 3 件です：TLS 証明書のホスト名検証の回避（CVE-2026-106069）、Brotli のデコードでの範囲外書き込みによるリモートコード実行の可能性（CVE-2026-111497）、NUL 文字を含む名前を dns.resolve が切り詰める問題（CVE-2026-105482）。サーバーのコードとデータは変わっておらず、お客様の操作は必要ありません。',
      },
      {
        'zh-TW': '桌面版內建的 Node.js 來自 Electron。Electron 官方還沒推出含這次修補的版本，推出後我們會在新版跟上。',
        'en-US': 'The Node.js built into the desktop app comes from Electron. Electron has not yet released a version with these fixes; we will follow in a new Navide release once it does.',
        'ja-JP': 'デスクトップ版に組み込まれている Node.js は Electron に由来します。Electron はまだ今回の修正を含むバージョンを公開していません。公開され次第、Navide の新しいバージョンで対応します。',
      },
      {
        'zh-TW': '介面多了六種語言（Beta）：德文、西班牙文、法文、巴西葡萄牙文、俄文和越南文。翻譯由 AI 分格完成、另一個 AI 分格審稿，還沒有母語者校對；法文介面把 AI 寫成 IA。到「設定 → 外觀」或第一次啟動時選擇。',
        'en-US': 'Six more interface languages (Beta): German, Spanish, French, Brazilian Portuguese, Russian and Vietnamese. AI panes translated them and a separate AI pane reviewed them; no native speaker has checked them yet. The French interface writes AI as IA. Pick one in Settings → Appearance, or at the first start.',
        'ja-JP': '表示言語が 6 つ増えました（ベータ）：ドイツ語、スペイン語、フランス語、ポルトガル語（ブラジル）、ロシア語、ベトナム語。AI pane が翻訳し、別の AI pane がレビューしましたが、ネイティブスピーカーによる確認はまだです。フランス語の表示では AI を IA と書きます。「設定 → 外観」または初回起動時に選べます。',
      },
      {
        'zh-TW': '聊天頻道（Telegram 等）不會再在電腦忙的時候收到「沒有文字輸出」或上一回合的回覆：Navide 會等讀到這一回合的文字再回。10 秒後狀態會顯示「正在讀取回覆」，超過 120 秒會先告訴你回覆稍後補送，讀到後就補上。',
        'en-US': 'Chat channels (Telegram and others) no longer get "no text output" or the previous turn\'s reply when the computer is busy: Navide waits until it has read this turn\'s text. After 10 seconds the status says the reply is being read; after 120 seconds the chat is told the reply will follow, and it does once read.',
        'ja-JP': 'チャンネル（Telegram など）で、コンピューターが混んでいるときに「テキスト出力なし」や前のターンの返信が届くことはなくなりました：Navide はこのターンのテキストを読み取ってから返信します。10 秒たつと「返信を読み取り中」と表示し、120 秒を過ぎると返信は後から届くと伝え、読み取れた時点で送ります。',
      },
      {
        'zh-TW': '本機（stdio）MCP 伺服器第一次啟動、npx 或 uvx 還在下載套件時，不會在 15 秒後就失敗：Navide 會一直等到它啟動完成或程序結束（最多 300 秒）。「設定 → MCP」會顯示啟動中，15 秒後說明第一次可能正在下載，失敗時顯示原因。',
        'en-US': 'A local (stdio) MCP server no longer fails after 15 seconds while npx or uvx downloads its package on the first start: Navide waits until it is up or its process exits (up to 300 seconds). Settings → MCP shows it as starting, explains after 15 seconds that a first run may be downloading, and shows why if it fails.',
        'ja-JP': 'ローカル（stdio）の MCP サーバーが初回起動で npx や uvx がパッケージをダウンロードしている間に、15 秒で失敗することはなくなりました：Navide は起動が完了するかプロセスが終了するまで（最大 300 秒）待ちます。「設定 → MCP」には起動中と表示され、15 秒後に初回はダウンロード中の可能性があると説明し、失敗した場合は理由を表示します。',
      },
      {
        'zh-TW': 'Windows 上的 Git 檢視不會再一直停在「git.status 逾時」：背景啟動的 git 和其他工具不會再在啟動時卡住，萬一某次 git 真的逾時，也會在兩秒內結束，不會拖住後面的操作。',
        'en-US': 'On Windows, the Git view no longer stays stuck on a git.status timeout: git and the other tools Navide starts in the background no longer hang at launch, and a git run that does time out ends within two seconds instead of holding up the ones after it.',
        'ja-JP': 'Windows で Git ビューが「git.status のタイムアウト」のまま止まることはなくなりました：Navide がバックグラウンドで起動する git などのツールは起動時に止まらなくなり、git が本当にタイムアウトした場合も 2 秒以内に終了し、後続の処理を妨げません。',
      },
      {
        'zh-TW': '每個版本的新版說明，現在也會同步發布到 Navide 官網的公告頁（navide.dev/news）。',
        'en-US': 'Each release\'s What\'s New is now also published on the Navide website\'s announcements page (navide.dev/news).',
        'ja-JP': '各バージョンの新機能のお知らせは、Navide のウェブサイトのお知らせページ（navide.dev/news）にも掲載されるようになりました。',
      },
      {
        'zh-TW': '電腦時鐘比 Registry 慢 5 分鐘以內時，Registry 的安裝和更新不會再全部被拒絕；差距更大時，會請你檢查電腦的日期和時間。',
        'en-US': 'A computer clock up to 5 minutes behind the Registry\'s no longer refuses every Registry install and update; a larger gap asks you to check the computer\'s date and time.',
        'ja-JP': 'コンピューターの時計が Registry より 5 分以内の遅れであれば、Registry からのインストールと更新がすべて拒否されることはなくなりました。それ以上ずれている場合は、コンピューターの日付と時刻を確認するよう案内します。',
      },
      {
        'zh-TW': 'Windows 新安裝後第一次啟動時，等待後端的時間從 45 秒延長到 120 秒（和 Linux 一樣），Microsoft Defender 掃描新檔案時，還在啟動的後端不會再被判定為啟動失敗；啟動畫面也會一直顯示到等待結束。',
        'en-US': 'On Windows, the first launch after a fresh install waits up to 120 seconds for the backend (was 45), as on Linux, so a backend still starting while Microsoft Defender scans the new files is no longer reported as failed to start; the startup screen stays up for the whole wait.',
        'ja-JP': 'Windows で新しくインストールした後の初回起動では、バックエンドを待つ時間が 45 秒から 120 秒に延びました（Linux と同じ）。Microsoft Defender が新しいファイルをスキャンしている間に、まだ起動中のバックエンドが起動失敗と判定されることはなくなり、起動画面も待っている間ずっと表示されます。',
      },
      {
        'zh-TW': '開很多 CLI 分格時，資源面板的風險檢查不會再讓後端凍結好幾秒，檢查結果不變。',
        'en-US': 'With many CLI panes open, the resource panel\'s risk check no longer freezes the backend for seconds at a time; its results are unchanged.',
        'ja-JP': 'CLI pane をたくさん開いていても、リソースパネルのリスクチェックでバックエンドが数秒止まることはなくなりました。チェックの結果は変わりません。',
      },
      {
        'zh-TW': 'Codex 分格的子 agent 結束時，不會再連帶結束父分格的這一回合；子 agent 的回覆不會被當成分格的回覆，也不會拿它的任務來為分格命名。',
        'en-US': 'In a Codex pane, a sub-agent finishing no longer ends the parent pane\'s turn; its reply is not taken as the pane\'s, and its task is not used to name the pane.',
        'ja-JP': 'Codex pane でサブ agent が終了しても、親 pane のターンが一緒に終わることはなくなりました。サブ agent の返信は pane の返信として扱われず、そのタスクで pane に名前が付くこともありません。',
      },
      {
        'zh-TW': '安全更新：Mermaid 圖表和 Monaco 編輯器用來清理 HTML 的 DOMPurify 升級到 3.4.17，修補已公開的安全公告（GHSA-cg2g-xh64-v4q7、GHSA-mrv2-3pqr-j5jr、GHSA-c6gr-qvv4-5v3f）。',
        'en-US': 'Security: DOMPurify, which Mermaid diagrams and the Monaco editor use to sanitize HTML, is updated to 3.4.17 for the published advisories GHSA-cg2g-xh64-v4q7, GHSA-mrv2-3pqr-j5jr and GHSA-c6gr-qvv4-5v3f.',
        'ja-JP': 'セキュリティ更新：Mermaid の図と Monaco エディターが HTML のサニタイズに使う DOMPurify を 3.4.17 に更新し、公開されたアドバイザリ（GHSA-cg2g-xh64-v4q7、GHSA-mrv2-3pqr-j5jr、GHSA-c6gr-qvv4-5v3f）に対応しました。',
      },
    ],
    note: {
      'zh-TW': 'Node.js 官方公告：https://nodejs.org/en/blog/vulnerability/october-2026-security-releases',
      'en-US': 'Node.js announcement: https://nodejs.org/en/blog/vulnerability/october-2026-security-releases',
      'ja-JP': 'Node.js の公式発表：https://nodejs.org/en/blog/vulnerability/october-2026-security-releases',
    },
  },
  {
    version: '0.2.28',
    title: {
      'zh-TW': '核准就生效：Navide 外掛不用重新啟動，agent 也能幫你整理視窗',
      'en-US': 'Approve and It Is Live: No Restart for Navide Plugins, and Agents Can Arrange Your Windows',
      'ja-JP': '承認すればすぐ有効：Navide プラグインは再起動不要、agent はウィンドウも整理できます',
    },
    highlights: [
      {
        'zh-TW': '核准的 Navide 外掛安裝和更新會立即生效，不用按「重新啟動」或重開 Navide。核准前對話框會說明這個外掛開著的畫面會重新載入；每次切換都記在公告中心，附「退回」上一版的按鈕。從檔案更新時會保留被取代的版本，退回它需要重新同意。',
        'en-US': 'Navide plugin installs and updates you approve take effect at once, without Restart or relaunching Navide. The dialog says beforehand that the plugin\'s open views reload; every switch is recorded in the announcements with Back to the previous version. A file update keeps the version it replaced, and going back to it asks for your consent again.',
        'ja-JP': '承認した Navide プラグインのインストールと更新はすぐに有効になり、再起動も Navide の再起動も不要です。承認の前に、そのプラグインの開いている画面が再読み込みされることをダイアログが説明します。切り替えはすべてお知らせに記録され、前のバージョンに戻すボタンが付きます。ファイルから更新した場合は置き換えたバージョンを保持し、そこへ戻すには改めて同意が必要です。',
      },
      {
        'zh-TW': 'agent 可以管理 Navide 視窗：列出所有視窗並切到前景、把某個分格或整個專案移到另一個視窗，以及關掉別的視窗或專案（不會關自己的，也不會結束 CLI）。每個動作都會顯示是哪個分格做的，並留下紀錄。',
        'en-US': 'Agents can arrange Navide windows: list them and bring one to the front, move a pane or a whole project to another window, and close another window or project (never their own, and no CLI ends). Every action shows which pane did it and is recorded.',
        'ja-JP': 'agent が Navide のウィンドウを整理できます：ウィンドウの一覧と前面への切り替え、pane やプロジェクト全体の別ウィンドウへの移動、ほかのウィンドウやプロジェクトのクローズ（自分自身は閉じず、CLI も終了しません）。どの操作も、どの pane が行ったかが表示され、記録されます。',
      },
      {
        'zh-TW': 'agent 用 cli_open_agent 開子分格時可以開在另一個專案裡，子分格仍然向開它的分格回報。',
        'en-US': 'An agent can open a child pane in another project with cli_open_agent; the child still reports back to the pane that opened it.',
        'ja-JP': 'agent は cli_open_agent で別のプロジェクトに子 pane を開けます。子 pane は開いた pane に引き続き報告します。',
      },
      {
        'zh-TW': '從本機資料夾載入的 Navide 外掛標示為「本機資料夾」，點開可以看到資料夾路徑、上次載入的時間和方式、是誰載入的，以及當時內容的指紋。',
        'en-US': 'A Navide plugin loaded from a folder is labelled Local folder; open it to see the folder path, when and how it last loaded, who loaded it and a fingerprint of its content at that load.',
        'ja-JP': 'フォルダーから読み込んだ Navide プラグインには「ローカルフォルダー」と表示されます。開くと、フォルダーのパス、前回の読み込み日時と方法、誰が読み込んだか、そのときの内容のフィンガープリントを確認できます。',
      },
      {
        'zh-TW': '行為改變：開發者模式設定被 Navide 以外的程式改過時不再算數，開關維持關閉、資料夾不會載入，直到你重新開啟或重新同意。0.2.27 有在用開發者模式的人，升級後要重新開啟一次，每個本機資料夾也要再同意一次。',
        'en-US': 'Behaviour change: Developer Mode settings changed by a program other than Navide no longer count; the switch stays off and the folder is not loaded until you turn it on or consent again. If you used Developer Mode in 0.2.27, turn it on once more after upgrading and consent to each local folder again.',
        'ja-JP': '動作の変更：Navide 以外のプログラムが変更した開発者モードの設定は無効になり、もう一度オンにするか同意し直すまで、スイッチはオフのまま、フォルダーも読み込まれません。0.2.27 で開発者モードを使っていた場合は、アップグレード後にもう一度オンにし、ローカルフォルダーごとに同意し直してください。',
      },
      {
        'zh-TW': '行為改變：被開發者或 Navide 撤回的 Testplace 測試版不再自動停用，而是標示「測試版已撤回」並問你一次要怎麼處理；離線或沒登入 Navide Cloud 的測試者也會收到通知。',
        'en-US': 'Behaviour change: a Testplace build withdrawn by its developer or by Navide is no longer disabled automatically; it is labelled Test build withdrawn and you are asked once what to do. Testers who are offline or signed out of Navide Cloud are told too.',
        'ja-JP': '動作の変更：開発者または Navide が取り下げた Testplace のテストビルドは自動で無効にならなくなり、「テストビルドは取り下げ済み」と表示して、どうするかを一度だけ尋ねます。オフラインの、または Navide Cloud にログインしていないテスターにも通知されます。',
      },
      {
        'zh-TW': '介面語言的預設值改了：系統語言不在 Navide 支援的清單裡時，介面改用英文（以前是繁體中文）。你在設定裡自己選過的語言不受影響。',
        'en-US': 'The default UI language has changed: when your system language is not one Navide supports, the interface now uses English (it used to be Traditional Chinese). A language you picked in Settings is not affected.',
        'ja-JP': '既定の表示言語が変わりました：システムの言語が Navide の対応言語にない場合、表示は英語になります（以前は繁体字中国語でした）。設定で選んだ言語はそのままです。',
      },
    ],
  },
  {
    version: '0.2.27',
    title: {
      'zh-TW': 'Navide 瀏覽器：agent 在自己的 Space 上網，你的分頁不會被搶走',
      'en-US': 'Navide Browser: Agents Browse in Their Own Spaces, Yours Stay Yours',
      'ja-JP': 'Navide ブラウザー：agent は自分の Space でブラウズし、あなたのタブは奪われません',
    },
    highlights: [
      {
        'zh-TW': 'Navide 瀏覽器：在 Navide 裡開真正的網頁，從 Navide 市集安裝（不隨 App 內建）。每個 agent 分格在自己的背景 Space 工作，你的 Space 有釘選標記，agent 預設碰不到；總覽卡片顯示縮圖和狀態（執行中、需要你處理、完成）。',
        'en-US': 'Navide Browser opens real web pages inside Navide. Install it from the Navide Marketplace; it does not ship with the App. Each agent pane works in its own background Space; your own Spaces are pinned and off limits to agents unless you let them in. The overview shows every Space with a thumbnail and its state (Running, Need your action, Done).',
        'ja-JP': 'Navide ブラウザーで Navide の中に本物の Web ページを開けます。Navide マーケットプレイスからインストールします（App には同梱されません）。agent の pane はそれぞれ自分のバックグラウンド Space で作業し、あなたの Space はピン留めされ、許可しない限り agent は使えません。一覧では各 Space のサムネイルと状態（実行中・対応が必要・完了）が表示されます。',
      },
      {
        'zh-TW': '人機交接：agent 需要你登入、過驗證碼或付款時會把 Space 交給你；你也可以隨時按「接手」。交還前 agent 的操作一律被擋下。',
        'en-US': 'Hand-offs: an agent hands you its Space when it needs you to sign in, solve a captcha or pay, and you can take over any time; its commands are refused until you hand the Space back.',
        'ja-JP': '受け渡し：ログインや CAPTCHA、支払いが必要になると agent が Space をあなたに渡します。いつでも操作を引き継ぐこともでき、戻すまで agent の操作はすべて拒否されます。',
      },
      {
        'zh-TW': '所有 Space 共用同一份登入資料，保存在這台電腦上；可在 Navide 瀏覽器的設定裡一鍵清除。',
        'en-US': 'All Spaces share one set of sign-ins kept on this computer; clear them from the Navide Browser settings.',
        'ja-JP': 'すべての Space は同じログイン情報を共有し、このコンピューターに保存されます。Navide ブラウザーの設定から消去できます。',
      },
      {
        'zh-TW': '從 .vsix 檔案安裝的 Navide 外掛，每次啟動和每次更新信任清單時都會再檢查一次。Navide 因安全問題下架的會被停用，只能移除；因其他原因被封鎖的會問你一次要繼續使用、停用或移除；開發者撤回的只會標示。「設定 → Navide 外掛」會一直標示它被封鎖的原因。',
        'en-US': 'A Navide plugin installed from a .vsix file is checked again at every start and every trust refresh. One Navide took down for a security reason is disabled and can only be removed; one blocked for another reason asks you once whether to keep using, disable or remove it; one its developer withdrew is only labelled. Settings → Navide Plugins keeps showing why it is blocked.',
        'ja-JP': '.vsix ファイルからインストールした Navide プラグインは、起動するたびと信頼リストを更新するたびに再確認されます。Navide がセキュリティ上の理由で取り下げたものは無効になり、削除だけができます。ほかの理由でブロックされたものは、使い続けるか、無効にするか、削除するかを一度だけ尋ねます。開発者が取り下げたものは表示だけです。「設定 → Navide プラグイン」には、ブロックされた理由が表示され続けます。',
      },
      {
        'zh-TW': '行為改變：從檔案安裝的 Navide 外掛現在會記下安裝檔的 digest。降回 0.2.26 時，記有 digest 或開發者簽章的本機安裝會被隔離，不會載入；回到 0.2.27 或之後的版本就會恢復。',
        'en-US': 'Behaviour change: a Navide plugin installed from a file now records the digest of its file. If you go back to 0.2.26, local installs that carry a digest or a developer signature are quarantined and not loaded; they come back on 0.2.27 or later.',
        'ja-JP': '動作の変更：ファイルからインストールした Navide プラグインは、インストール元ファイルのダイジェストを記録するようになりました。0.2.26 に戻すと、ダイジェストや開発者の署名が記録されたローカルインストールは隔離され、読み込まれません。0.2.27 以降に戻すと元に戻ります。',
      },
    ],
  },
  {
    version: '0.2.26',
    title: {
      'zh-TW': '從聊天室喚醒分格、只接回上次開著的分格、從檔案或資料夾安裝 Navide 外掛（清楚標示來源）',
      'en-US': 'Wake a Pane From Its Chat, Resume Only What Was Running, and Install Navide Plugins From a File or Folder — With Their Source Shown',
      'ja-JP': 'チャットから pane を起動、前回動いていた pane だけを再開、ファイルやフォルダーから Navide プラグインをインストール（提供元を明示）',
    },
    features: [
      {
        icon: '▶️',
        name: { 'zh-TW': '從聊天室喚醒', 'en-US': 'Wake from chat', 'ja-JP': 'チャットから起動' },
        tagline: {
          'zh-TW': '分格不在線上時，按「▶️ 喚醒」把它接回原本的對話；離線時傳的訊息會依序送進去。',
          'en-US': 'When a pane is offline, press ▶️ 喚醒 to bring it back on its own conversation; what you sent meanwhile goes in, in order.',
          'ja-JP': 'pane がオフラインのとき「▶️ 喚醒」を押すと元の会話に戻り、その間に送ったメッセージが順番に届きます。',
        },
        where: { 'zh-TW': '聊天室 → 分格離線時的回覆', 'en-US': 'Chat → the offline reply', 'ja-JP': 'チャット → オフライン時の返信' },
      },
      {
        icon: '🔁',
        name: { 'zh-TW': '接續範圍「自動」', 'en-US': 'Resume scope Auto', 'ja-JP': '再開する範囲「自動」' },
        tagline: {
          'zh-TW': '只接回上次關閉 Navide 時還在執行的分格。',
          'en-US': 'Bring back only the panes still running when Navide last closed.',
          'ja-JP': '前回 Navide を閉じたときに動いていた pane だけを再開します。',
        },
        where: { 'zh-TW': '設定 → 一般 → 恢復範圍', 'en-US': 'Settings → General → Resume scope', 'ja-JP': '設定 → 一般 → 再開する範囲' },
      },
      {
        icon: '📦',
        name: { 'zh-TW': '從檔案或資料夾安裝', 'en-US': 'Install from a file or folder', 'ja-JP': 'ファイルやフォルダーからインストール' },
        tagline: {
          'zh-TW': '從 .vsix 檔案安裝 Navide 外掛，或在開發者模式從資料夾載入；兩者都未經 Navide 審核，畫面會標明。',
          'en-US': 'Install a Navide plugin from a .vsix file, or load one from a folder in Developer Mode; neither is reviewed by Navide, and it says so.',
          'ja-JP': '.vsix ファイルから Navide プラグインをインストール、または開発者モードでフォルダーから読み込めます。どちらも Navide の審査を受けておらず、画面に明示されます。',
        },
        where: { 'zh-TW': '設定 → Navide 外掛', 'en-US': 'Settings → Navide Plugins', 'ja-JP': '設定 → Navide プラグイン' },
      },
    ],
    highlights: [
      {
        'zh-TW': '喚醒：分格不在線上時，聊天室可以按「▶️ 喚醒」接回原本的對話；離線期間的訊息最多暫存 20 則、30 分鐘，喚醒後依序送進去。絕不會開新對話。',
        'en-US': 'Wake: a chat can wake an offline pane back onto its own conversation; up to 20 messages from the last 30 minutes are kept and sent in order. It never starts a new conversation.',
        'ja-JP': '起動：pane がオフラインのとき、チャットから「▶️ 喚醒」で元の会話に戻せます。オフラインの間のメッセージは最大 20 件・30 分まで保留され、起動後に順番に送られます。新しい会話は決して始めません。',
      },
      {
        'zh-TW': '接續範圍「自動」：只接回上次關閉 Navide 時還在執行的分格。',
        'en-US': 'Resume scope Auto brings back only the panes still running when Navide last closed.',
        'ja-JP': '再開する範囲「自動」：前回 Navide を閉じたときにまだ動いていた pane だけを再開します。',
      },
      {
        'zh-TW': '從 .vsix 檔案安裝、開發者模式從資料夾載入；兩者都未經 Navide 審核，對話框會標明，必須勾選了解風險才能同意。自架 Registry 只在開發者模式開著時使用。',
        'en-US': 'Install a Navide plugin from a .vsix file, or load one from a folder in Developer Mode; neither is reviewed by Navide, the dialog says so, and you must acknowledge the risk. A self-hosted Registry is used only in Developer Mode.',
        'ja-JP': '.vsix ファイルからのインストールと、開発者モードでのフォルダーからの読み込み。どちらも Navide の審査を受けておらず、ダイアログに明示され、リスクを理解したことを確認しないと同意できません。自前の Registry は開発者モードがオンのときだけ使われます。',
      },
      {
        'zh-TW': '來源標記：每個 Navide 外掛都標示來源與審核狀態；本機或測試套件在 Navide 自己的介面上也有標記。揭露卡也會寫明 Navide 外掛的畫面可以連網。',
        'en-US': 'Every Navide plugin shows its source and review; local and test packages are also marked in Navide’s own chrome. The disclosure card also says that a Navide plugin’s views can reach the network.',
        'ja-JP': '提供元の表示：すべての Navide プラグインに提供元と審査の状態が表示され、ローカルやテスト用のパッケージは Navide 自身の画面にも印が付きます。開示カードには、Navide プラグインのビューがネットワークに接続できることも記載されます。',
      },
      {
        'zh-TW': '行為改變：送出後無法確認 CLI 有收到的訊息，會標成「未確認」，不再當成已送達；排程把它記成錯誤。',
        'en-US': 'Behaviour change: a message Navide cannot confirm the CLI took is reported as unconfirmed, not delivered; a scheduled run records it as an error.',
        'ja-JP': '動作の変更：CLI が受け取ったことを確認できないメッセージは「未確認」と表示され、送信済みとして扱われなくなりました。スケジュール実行ではエラーとして記録されます。',
      },
      {
        'zh-TW': '揭露總覽移到 設定 → Navide 外掛 頁面最下方。',
        'en-US': 'The Disclosure overview moved to the bottom of Settings → Navide Plugins.',
        'ja-JP': '開示の一覧は「設定 → Navide プラグイン」ページの一番下に移りました。',
      },
      {
        'zh-TW': '修正：大結果處理完後 helper 不再一直佔用約 339 MiB；pipeline 中止後可以重新開始；Linux 正式版的 `LD_LIBRARY_PATH` 不再傳給子程序。',
        'en-US': 'Fixed: the result helper no longer holds ~339 MiB when idle; a pipeline can start again after an abort; the Linux build’s `LD_LIBRARY_PATH` no longer leaks into spawned processes.',
        'ja-JP': '修正：大きな結果の処理後、helper が約 339 MiB を使い続けなくなりました。中断した pipeline を再び開始できます。Linux 製品版の `LD_LIBRARY_PATH` が子プロセスに渡らなくなりました。',
      },
    ],
  },
  {
    version: '0.2.25',
    major: true,
    title: {
      'zh-TW': 'Agent 可以使用 Navide 外掛的工具（每一步都由你同意）、Guard 更周全也更安靜、Telegram 選單改版、介面縮放重開後會保留',
      'en-US': 'Agents Can Use Navide Plugin Tools (With Your Consent), a More Thorough and Quieter Guard, a New Telegram Menu, and Interface Scale That Survives a Restart',
      'ja-JP': 'エージェントが Navide プラグインのツールを使えるように（すべてあなたの同意のうえで）、Guard がより確実に、より静かに、Telegram のメニューを刷新、表示倍率が再起動後も保たれるように',
    },
    features: [
      {
        icon: '🧩',
        name: { 'zh-TW': 'Agent 使用外掛工具', 'en-US': 'Plugin tools for agents', 'ja-JP': 'エージェント向けプラグインツール' },
        tagline: {
          'zh-TW': '第三方 Navide 外掛可以提供工具給 agent 呼叫。預設關閉，打開後也只有你同意過的外掛和工具才會出現。',
          'en-US': 'Third-party Navide plugins can offer tools for agents to call. Off by default, and once on, only plugins and tools you agreed to appear.',
          'ja-JP': 'サードパーティ製 Navide プラグインがエージェント向けのツールを提供できます。初期設定はオフで、オンにしても同意したプラグインとツールだけが使われます。',
        },
        where: {
          'zh-TW': '設定 → Navide 外掛 → 原生後端',
          'en-US': 'Settings → Navide Plugins → Native backends',
          'ja-JP': '設定 → Navide プラグイン → ネイティブバックエンド',
        },
      },
      {
        icon: '✅',
        name: { 'zh-TW': '核准卡', 'en-US': 'Approval card', 'ja-JP': '承認カード' },
        tagline: {
          'zh-TW': 'Agent 申請安裝、更新、移除 Navide 外掛，或重新啟用你停用的外掛時，一定要你在核准卡上按下核准才會執行。',
          'en-US': 'When an agent asks to install, update or remove a Navide plugin, or to re-enable one you disabled, nothing happens until you approve it on the card.',
          'ja-JP': 'エージェントが Navide プラグインのインストール、更新、削除、またはあなたが無効にしたプラグインの再有効化を求めたときは、承認カードであなたが承認するまで何も実行されません。',
        },
        where: { 'zh-TW': '主視窗會跳出', 'en-US': 'Pops up in the main window', 'ja-JP': 'メインウィンドウに表示されます' },
      },
      {
        icon: '🔍',
        name: { 'zh-TW': '活動與揭露', 'en-US': 'Activity and disclosure', 'ja-JP': 'アクティビティと開示' },
        tagline: {
          'zh-TW': '安裝前先看外掛會做什麼、風險多高；安裝後看它實際做了什麼，包括沒宣告就使用的部分。',
          'en-US': 'Before installing, see what a plugin does and how risky it is; afterwards, see what it actually did, including anything it did not declare.',
          'ja-JP': 'インストール前にプラグインが何をするか、リスクがどれくらいかを確認でき、インストール後は宣言していない操作も含めて実際に何をしたかを確認できます。',
        },
        where: {
          'zh-TW': '設定 → Navide 外掛 → 揭露總覽',
          'en-US': 'Settings → Navide Plugins → Disclosure overview',
          'ja-JP': '設定 → Navide プラグイン → 開示の一覧',
        },
      },
    ],
    highlights: [
      {
        'zh-TW': 'Navide 外掛平台：在「設定 → Navide 外掛 → 原生後端」打開開關後，agent 就能呼叫第三方 Navide 外掛提供的工具；只有你同意過的外掛和工具才會出現，外掛一更新、工具一改變，就會再問你一次。Agent 也可以申請安裝、更新、移除 Navide 外掛，或重新啟用你停用的外掛，但一定要你在主視窗的核准卡上按下核准才會執行，按拒絕就什麼都不變。每個外掛在 Navide 市集都有揭露卡，安裝前就看得到風險等級、宣告的權限，以及掃描發現但沒有宣告的項目。安裝後，「權限、授予與活動」會列出外掛實際讀了哪些檔案、跑了哪些指令、agent 對它做了什麼，沒宣告就使用的部分會用紅字標出。外掛的背景程式用太多資源時，Navide 會通知你，由你決定「停止」或「繼續執行」，不再自動關掉。',
        'en-US': 'The Navide plugin platform: turn on the switch in Settings → Navide Plugins → Native backends and agents can call tools that third-party Navide plugins provide. Only plugins and tools you agreed to appear, and you are asked again whenever a plugin updates or a tool changes. Agents can also ask to install, update or remove a Navide plugin, or to re-enable one you disabled, but nothing happens until you press Approve on the card in the main window; Reject changes nothing. Every plugin in the Navide Marketplace has a disclosure card, so before installing you can see its risk level, its declared permissions and anything the scan found that it did not declare. After installing, “Permissions, grants and activity” lists which files the plugin read, which commands it ran and what agents did to it, with anything used without being declared marked in red. When a plugin’s background process uses too many resources, Navide tells you and you choose Stop or Keep running, instead of it being shut down on its own.',
        'ja-JP': 'Navide プラグインのプラットフォーム：「設定 → Navide プラグイン → ネイティブバックエンド」でスイッチをオンにすると、エージェントがサードパーティ製 Navide プラグインのツールを呼び出せるようになります。同意したプラグインとツールだけが使われ、プラグインが更新されたりツールが変わったりすると、もう一度確認します。エージェントは Navide プラグインのインストール、更新、削除、またはあなたが無効にしたプラグインの再有効化を求めることもできますが、メインウィンドウの承認カードであなたが承認するまで何も実行されず、拒否すれば何も変わりません。Navide マーケットプレイスの各プラグインには開示カードがあり、インストール前にリスクの度合い、宣言された権限、スキャンで見つかったのに宣言されていない項目を確認できます。インストール後は「権限・付与・アクティビティ」に、プラグインが実際に読んだファイル、実行したコマンド、エージェントがそのプラグインに行った操作が表示され、宣言せずに使ったものは赤で示されます。プラグインのバックグラウンドプロセスがリソースを使いすぎたときは、自動で止めずに通知し、「停止」か「実行を続ける」かをあなたが選べます。',
      },
      {
        'zh-TW': 'Navide Guard：搜尋碰到憑證位置（例如 ~/.ssh、~/.aws）也會被檢查，Claude 的 Grep、Glob，以及 Qwen Code、Copilot CLI 的搜尋都算在內，同時給了好幾個搜尋路徑時每一個都會檢查。在設定把 Guard 關掉後，就不會再跳出 Guard 的通知或要你確認，不再打擾你。',
        'en-US': 'Navide Guard: searches that touch a credential location (such as ~/.ssh or ~/.aws) are checked too, including Claude’s Grep and Glob and the searches of Qwen Code and Copilot CLI, and every search path is checked when several are given. With Guard switched off in Settings, Guard no longer shows notices or asks you to confirm, so it stays out of your way.',
        'ja-JP': 'Navide Guard：認証情報の場所（~/.ssh や ~/.aws など）に触れる検索もチェックするようになりました。Claude の Grep と Glob、Qwen Code と Copilot CLI の検索も対象で、検索パスが複数あるときはすべてをチェックします。設定で Guard をオフにすると、Guard の通知や確認は表示されなくなり、作業の邪魔をしません。',
      },
      {
        'zh-TW': 'Telegram：原本的 /menu 改成三個指令，/prompts 開 Prompt、/skills 開技能、/mcp 列出 MCP 伺服器（只能查看）。傳 /menu 會提示你改用這三個指令，並附上對應的按鈕。',
        'en-US': 'Telegram: the old /menu becomes three commands: /prompts opens your Prompts, /skills your skills, and /mcp lists your MCP servers (view only). Sending /menu points you to these three, with a button for each.',
        'ja-JP': 'Telegram：これまでの /menu は 3 つのコマンドに分かれました。/prompts でプロンプト、/skills でスキルを開き、/mcp で MCP サーバーを一覧します（閲覧のみ）。/menu を送ると、この 3 つを使うよう案内し、それぞれのボタンを表示します。',
      },
      {
        'zh-TW': '介面縮放：在「設定 → 外觀」調好的介面縮放，重開 Navide 後會保留，不會再回到 100%。',
        'en-US': 'Interface scale: the scale you set in Settings → Appearance is kept when you restart Navide, instead of going back to 100%.',
        'ja-JP': '表示倍率：「設定 → 外観」で設定した表示倍率が、Navide を再起動しても 100% に戻らず保たれるようになりました。',
      },
      {
        'zh-TW': '其他修正與注意：Loop：evolve 超過預算時會自動中斷，Loop 也會停下來。~/.claude/secrets 的保護不只用在搜尋，直接讀取時也會要求確認。在 Telegram 送出 stop 之後，按「繼續」不會重開 Loop，要回到桌面重開。另外，明確中斷分格時 Loop 也會一起停；存了好幾個 MCP 登入的 Claude 帳號現在可以正常切換；在 Windows 上，外掛工具可以用 C:\\ 這類磁碟代號的工作區路徑；外掛名稱和路徑裡看不見的字元會被顯示出來，避免被偽裝成別的外掛。',
        'en-US': 'Other fixes and notes: Loop: when an evolve run goes over its budget it is interrupted automatically, and its Loop stops too. The protection for ~/.claude/secrets covers reading it directly, not just searching it, so a direct read also asks you to confirm. After sending stop from Telegram, pressing Continue does not restart the Loop; restart it on the desktop. Also, explicitly interrupting a pane stops its Loop as well; Claude accounts holding several MCP logins can now be switched; on Windows, Navide plugin tools accept a drive-letter workspace path such as C:\\…; and invisible characters in Navide plugin names and paths are spelled out, so one plugin cannot pass itself off as another.',
        'ja-JP': 'そのほかの修正と注意：Loop：evolve が予算を超えると自動で中断され、Loop も止まります。~/.claude/secrets の保護は検索だけでなく直接の読み取りにも及び、直接読み取るときも確認を求めます。Telegram から stop を送ったあとに「続行」を押しても Loop は再開しないため、デスクトップで再開してください。また、ペインを明示的に中断すると Loop も止まります。複数の MCP ログインを保存した Claude アカウントも切り替えられるようになりました。Windows では、Navide プラグインのツールが C:\\… のようなドライブ文字のワークスペースパスを受け付けます。Navide プラグインの名前やパスに含まれる見えない文字は表示されるようになり、別のプラグインになりすませなくなりました。',
      },
    ],
  },
  {
    version: '0.2.24',
    title: {
      'zh-TW': 'Telegram 待確認提示更好回覆、聊天訊息不再被誤擋、Linux 語音朗讀會出聲',
      'en-US': 'Telegram Prompts That Are Easier to Answer, Chat Messages No Longer Refused, and Read Aloud on Linux',
      'ja-JP': 'Telegram の確認待ちに答えやすく、チャットのメッセージが誤って拒否されなくなり、Linux で読み上げが鳴るようになりました',
    },
    highlights: [
      {
        'zh-TW': 'Telegram 待確認提示：在聊天輸入 /pending，就會把這個聊天裡所有還在等確認的提示重新列出，附上分格名稱、等了幾分鐘、選項和按鈕。分格在等確認時你傳訊息過去，收到的警告現在也會附上提示內容、選項和按鈕，並引用原本那則提示。畫面上的確認如果已經換了，你的回覆不會送出，聊天會收到最新的確認讓你重新選。Navide 只會補上 bot 指令選單缺少的項目，不會覆蓋你原本的指令。傳錯訊息時，/cancel 會撤回還沒送進分格的訊息；「已收到，等分格空檔」的回覆也附上「撤回」和「中斷」按鈕。用 stop 中斷後，回覆會寫出分格名稱和還在排隊的則數，按「▶️ 繼續」、傳 /resume，或直接傳下一則訊息，就能讓分格繼續。',
        'en-US': 'Telegram prompts waiting for an answer: type /pending in a chat to list every prompt still waiting there again, with the pane name, how long it has waited, its options and buttons. The warning you get when you write to a waiting pane now carries the prompt, its options and buttons, and quotes the original prompt. If the prompt on screen has changed, your answer is not sent, and the chat gets the current prompt to choose again. Navide only adds the bot commands it needs that are missing; your own commands are never replaced. Sent something by mistake? /cancel withdraws messages that have not reached the pane yet, and the “received, waiting for the pane” reply has Withdraw and Interrupt buttons. After stop, the reply names the pane and how many messages are still queued, and ▶️ Continue, /resume or simply your next message lets the pane carry on.',
        'ja-JP': 'Telegram の確認待ち：チャットで /pending と送ると、そのチャットでまだ回答を待っている確認がすべて、ペイン名、待ち時間、選択肢、ボタン付きで改めて表示されます。確認待ちのペインにメッセージを送ったときの警告にも、確認の内容、選択肢、ボタンが付き、元の確認メッセージを引用するようになりました。画面の確認が変わっていた場合、回答は送られず、最新の確認がチャットに届くので選び直せます。Navide は bot のコマンド一覧に足りない項目だけを追加し、既存のコマンドを上書きしません。間違えて送ったときは、/cancel でまだペインに届いていないメッセージを取り消せます。「受け取りました、ペインの空きを待っています」の返信にも「取り消し」と「中断」のボタンが付きます。stop で中断すると、返信にペイン名とまだ待っている件数が表示され、「▶️ 続行」、/resume、または次のメッセージを送るだけでペインが再開します。',
      },
      {
        'zh-TW': '頻道聊天訊息不再被當成 agent 而擋下：之前一分鐘內傳第六則就會收到「訊息沒有送進分格（rate-limit）」，連重送也被擋。現在人傳的聊天訊息上限是每個分格每分鐘 30 則，超過時會告訴你幾秒後可以重送。從聊天頻道送進來的訊息也有專屬的通知樣式：紅色標題列寫著「外部頻道 · 平台 · 傳送者」。頻道標籤現在一律顯示 bot 的名字（平台 · bot），不再顯示聊天對象，完整資訊放在提示框。Claude 讀取圖片時的說明不會再以「你：[Image: …]」轉到聊天；貼了圖片的訊息會轉送你打的文字加上「🖼 圖片 ×N」。「工作中」的狀態也不會再卡住、等不到 ✅。',
        'en-US': 'Chat messages are no longer limited like an agent’s: a sixth message within a minute used to get “message not delivered to pane (rate-limit)”, and resends were refused too. A person’s chat messages now have a cap of 30 per minute per pane, and past it the chat is told how many seconds to wait before resending. Deliveries from a chat channel also get their own toast, with a red header reading “External channel · platform · sender”. Channel labels now name the bot (platform · bot) instead of the person you chat with, with the full detail in the tooltip. Claude’s notes about an image it read are no longer forwarded as “You: [Image: …]”; a message with pasted images forwards your typed text plus “🖼 Image ×N”. The “working” status no longer gets stuck before ✅.',
        'ja-JP': 'チャンネルのチャットのメッセージが、エージェントと同じ制限で拒否されなくなりました。以前は 1 分間に 6 通目を送ると「メッセージがペインに届きませんでした（rate-limit）」となり、再送も拒否されていました。人が送るチャットのメッセージは、ペインごとに 1 分間 30 通までになり、超えたときは何秒後に再送できるかを伝えます。チャットのチャンネルから届いたメッセージには専用の通知も加わり、赤い見出しに「外部チャンネル · プラットフォーム · 送信者」と表示されます。チャンネルのラベルは、チャットの相手ではなく bot の名前（プラットフォーム · bot）を表示するようになり、詳しい情報はツールチップに出ます。Claude が画像を読んだときのメモは「あなた：[Image: …]」としてチャットに転送されなくなり、画像を貼り付けたメッセージは入力した文字に「🖼 画像 ×N」を添えて転送します。「作業中」の表示が ✅ にならないまま残ることもなくなりました。',
      },
      {
        'zh-TW': 'Linux 上的語音朗讀現在真的會出聲。Windows 的語音設定提示改成指向「設定 › 時間與語言 › 語音」，不再是 macOS 的路徑。',
        'en-US': 'Read aloud now speaks on Linux. On Windows, the voice settings hint points at Settings › Time & language › Speech instead of a macOS path.',
        'ja-JP': 'Linux でも読み上げの音声が出るようになりました。Windows の音声設定の案内は、macOS のパスではなく「設定 › 時刻と言語 › 音声認識」を示すようになりました。',
      },
      {
        'zh-TW': '其他修正：Git 監看剛好大量寫入時結束 Navide，後端不會再卡住或多等。排程工作的擁有者會跟著續接的對話走，原本的分格關掉或重建後，接手同一段對話的分格仍能修改它。用 navide-plugin init 建立的外掛現在可以安裝。外掛開發文件已更正，並會在與 SDK 不一致時讓 CI 失敗；外掛後端的錯誤訊息也會完整保留。',
        'en-US': 'Also fixed: quitting Navide while the Git watcher is recording a burst no longer hangs or delays the backend. A scheduled job’s owner follows a resumed conversation, so the pane that takes over the conversation can still change the job after the original pane is closed or rebuilt. A plugin created with navide-plugin init now installs. The plugin developer docs are corrected, and CI now fails when they drift from the SDK; plugin backend error messages are kept in full.',
        'ja-JP': 'そのほかの修正：Git の監視が大量に記録している最中に Navide を終了しても、バックエンドが止まったり待たされたりしなくなりました。スケジュールしたジョブの所有者は再開した会話に引き継がれるため、元のペインを閉じたり作り直したりしても、その会話を引き継いだペインからジョブを変更できます。navide-plugin init で作成したプラグインがインストールできるようになりました。プラグイン開発者向けドキュメントを修正し、SDK と食い違うと CI が失敗するようにしました。プラグインのバックエンドのエラーメッセージも省かれずに残ります。',
      },
    ],
  },
  {
    version: '0.2.23',
    title: {
      'zh-TW': '解除綁定的頻道聊天不再收到分格的回覆、狀態列通知鈴鐺、Windows 與 Linux 的快速鍵和視窗修正、安全性加強',
      'en-US': 'Unbound Channel Chats Stay Unbound, a Notifications Bell, Windows and Linux Shortcut and Window Fixes, and Security Hardening',
      'ja-JP': '紐づけを解除したチャットにペインの返信が届かなくなりました、ステータスバーの通知ベル、Windows と Linux のショートカットとウィンドウの修正、セキュリティの強化',
    },
    highlights: [
      {
        'zh-TW': 'Telegram 等頻道聊天：分格的回合結束時沒有文字，Navide 會先保留這則請求，最多等 120 秒讓文字送到。在 0.2.22 裡，如果在這段等待中解除綁定（或分格關掉了），分格的下一則回覆，連你在鍵盤上打的那一則，都可能被送到已解除綁定的聊天。現在解除綁定會一併丟掉保留的請求，不會再有任何內容送到那個聊天。「Channel 連線監控」的每一列現在會同時顯示連線的兩端：分格（已關閉的會標上「已關閉」）以及平台、bot 和聊天名稱。',
        'en-US': 'Telegram and other channel chats: when a pane’s turn ends without text, Navide holds the chat request for up to 120 s for that text. In 0.2.22, if the chat was unbound (or the pane went away) during that wait, the pane’s next reply, even one typed at the keyboard, could be sent to the unbound chat. Unbinding now drops the held request, so nothing more is sent to that chat. Each row in Channel connections now shows both ends of its link: the pane (marked “Closed” when it is gone) and the platform, bot and chat name.',
        'ja-JP': 'Telegram などのチャンネルのチャット：ペインのターンがテキストなしで終わると、Navide はそのテキストを最大 120 秒待つあいだリクエストを保留します。0.2.22 では、この待ち時間中にチャットの紐づけを解除する（またはペインがなくなる）と、ペインの次の返信が、キーボードから入力したものも含めて、紐づけを解除したチャットに送られることがありました。紐づけを解除すると保留中のリクエストも破棄されるようになり、そのチャットには何も送られなくなりました。「チャンネル接続」の各行には接続の両端が表示されるようになりました。ペイン（なくなったものは「閉じています」と表示）と、プラットフォーム、bot、チャット名です。',
      },
      {
        'zh-TW': 'Windows 與 Linux 快速鍵改變：主視窗側欄分頁改成 Ctrl+Alt+1–5，設定改成 Ctrl+,。這些按鍵不會再傳給終端機分格裡的 CLI。Ctrl+1–9 仍然是選擇 CLI 類型。在 AltGr+數字會打出字元的鍵盤配置上（例如德文的 ² 和 ³），那個數字鍵照樣打出字元，不會切換分頁。macOS 不變。',
        'en-US': 'Windows and Linux shortcuts change: the main window’s sidebar tabs are now Ctrl+Alt+1–5 and Settings is Ctrl+,. Those keys no longer reach the CLI in a terminal pane. Ctrl+1–9 still selects the CLI type. On keyboard layouts where AltGr+digit types a character (German ² and ³, for example), that digit keeps typing the character and does not switch tabs. macOS is unchanged.',
        'ja-JP': 'Windows と Linux のショートカットが変わりました：メインウィンドウのサイドバーのタブは Ctrl+Alt+1〜5、設定は Ctrl+, になりました。これらのキーはターミナルのペインの CLI には送られなくなります。Ctrl+1〜9 は引き続き CLI の種類を選びます。AltGr+数字で文字が入力されるキーボード配列（たとえばドイツ語の ² と ³）では、その数字キーはこれまでどおり文字を入力し、タブは切り替わりません。macOS は変わりません。',
      },
      {
        'zh-TW': '狀態列新增通知鈴鐺：一眼就能看出系統通知和提示音是否開著，系統拒絕通知權限時會顯示警示點。點一下就能直接切換「系統通知」和「提示音」，也能看到通知權限狀態，或前往通知設定。',
        'en-US': 'A notifications bell in the status bar shows at a glance whether system notifications and the notification sound are on, with a warning dot when the system has denied notifications. Click it to switch “System notifications” and “Notification sound” on the spot, see the permission status, or go to Notification settings.',
        'ja-JP': 'ステータスバーに通知ベルが加わりました。システム通知と通知音がオンかどうかがひと目でわかり、システムが通知を許可していないときは警告の点が付きます。クリックすると「システム通知」と「通知音」をその場で切り替えられ、通知の許可状態の確認や通知の設定への移動もできます。',
      },
      {
        'zh-TW': '更容易看出分格出了問題：agent CLI 以非 0 代碼結束時，標題列會顯示「⚠ 已結束（代碼 N）」；回合進行中超過 20 分鐘沒有任何紀錄或輸出時，會顯示「⏳ 超過 20 分鐘沒有動靜」，只是提醒，不會中斷任何東西。Git 面板讀不到歷史或某個 commit 時，會顯示「讀取失敗：原因」，不再看起來像沒有新 commit。',
        'en-US': 'Easier to see when a pane is in trouble: an agent CLI that ends with a non-zero code shows “⚠ Exited (code N)” in its title bar, and a turn with no log activity and no output for 20 minutes shows “⏳ No activity 20+ min”, as a reminder only; nothing is interrupted. When the Git panel cannot read the history or a commit, it says “Read failed: <reason>” instead of looking like there are no new commits.',
        'ja-JP': 'ペインの問題に気づきやすくなりました：エージェントの CLI が 0 以外のコードで終了すると、タイトルバーに「⚠ 終了（コード N）」と表示されます。ターンの途中で 20 分以上ログにも画面にも動きがないと「⏳ 20 分以上動きなし」と表示されますが、通知だけで何も中断しません。Git パネルが履歴やコミットを読み込めないときは、新しいコミットがないように見えるのではなく「読み込みに失敗しました：理由」と表示します。',
      },
      {
        'zh-TW': '沒有分格的工作區分頁只顯示一句說明、一個「開啟 Agent」按鈕（打開側欄的 Agents 分頁），以及「或執行流程 ▶」連結。歡迎視窗的最近清單中，狀態標籤、時間和「找不到資料夾」提示都會依介面語言顯示，主要按鈕改用強調色。',
        'en-US': 'A workspace tab with no panes shows one sentence, an “Open Agent” button that opens the sidebar’s Agents tab, and an “or run the pipeline ▶” link. In the Welcome window, the recent list’s state badges, times and “Folder not found” tooltip are translated, and the primary button uses the accent colour.',
        'ja-JP': 'ペインのないワークスペースのタブには、一文の説明と、サイドバーの「エージェント」タブを開く「エージェントを開く」ボタン、「またはパイプラインを実行 ▶」のリンクだけが表示されます。ようこそ画面の最近使用した項目では、状態の表示、時刻、「フォルダが見つかりません」の表示が日本語になり、主ボタンはアクセントカラーになりました。',
      },
      {
        'zh-TW': '設定：Navide Cloud 移到原本的「Navide 外掛」群組，群組改名為「Navide 支援」。Navide Cloud › 同步依照側欄「Agent 資產」的順序和名稱，每一頁列一列；MCP、技能和 Prompt 技能可以打開，記憶、憑證與金鑰和擴充呈灰色，標示「尚未支援同步」。',
        'en-US': 'Settings: Navide Cloud moves into the group formerly called “Navide Plugins”, now “Navide Services”. Navide Cloud › Sync lists one row per Agent Assets page, in the sidebar’s order and under its names: MCP, Skills and Prompts can be turned on, while Memory, Credentials & keys and Extensions are greyed out as “not syncable yet”.',
        'ja-JP': '設定：Navide Cloud は、以前「Navide プラグイン」だったグループに移り、グループ名は「Navide サービス」になりました。Navide Cloud › 同期には、サイドバーの「エージェント資産」と同じ順序と名前で 1 ページ 1 行が並びます。MCP、スキル、プロンプトはオンにでき、メモリ、認証情報とキー、拡張機能はグレーで「まだ同期できません」と表示されます。',
      },
      {
        'zh-TW': 'Navide 外掛更可靠：連不上 Registry 時，之前找到的外掛更新不會再消失，每個套件都會保留最後一次找到的更新。在「Navide 外掛」和「Navide 市集」裡，移除外掛、重新讀取已安裝清單或切換「接收預覽版」失敗時，現在會顯示錯誤，不會再默默失敗。',
        'en-US': 'More reliable Navide plugins: when the Registry cannot be reached, updates found earlier no longer disappear; each package keeps its last known update. In Navide Plugins and Navide Marketplace, a failed plugin removal, installed-list reload or “Get pre-releases” switch now shows an error instead of failing silently.',
        'ja-JP': 'Navide プラグインの信頼性を改善：Registry に接続できないときも、以前見つかったプラグインの更新が消えなくなり、各パッケージは最後に見つかった更新を保持します。「Navide プラグイン」と「Navide マーケットプレイス」で、プラグインの削除、インストール済み一覧の再読み込み、「プレリリースを受け取る」の切り替えに失敗したときは、黙って失敗せずにエラーを表示するようになりました。',
      },
      {
        'zh-TW': '切換版面（從格線改成側欄、聚焦或全螢幕）後，終端機分格的欄寬可能被鎖得比分格窄。這時在分格的右鍵選單選「填滿分格寬度」，就能改用分格的完整寬度；這個選項只在欄寬被鎖住時出現，上方較早的輸出可能會有幾行重新換行。',
        'en-US': 'After switching the layout from Grid to sidebar, spotlight or fullscreen, a terminal pane’s columns can stay locked narrower than the pane. Its right-click menu now offers “Fit to pane width” to use the full width; it appears only while the pane is capped, and older output above may re-wrap a few lines.',
        'ja-JP': 'レイアウトをグリッドからサイドバー、スポットライト、フルスクリーンに切り替えたあと、ターミナルのペインの桁数がペインより狭く固定されることがあります。そのときはペインの右クリックメニューの「ペイン幅に合わせる」でペインの全幅を使えます。この項目は桁数が固定されているときだけ表示され、上の古い出力は数行折り返し直される場合があります。',
      },
      {
        'zh-TW': '通知更好分辨：從其他裝置（透過 Navide Cloud）或聊天頻道（Telegram、LINE 等）送來的訊息，改用專屬的紅色「外部」通知，顯示 8 秒，取代原本誤標成「來自其他工作區」的那則。Navide Guard 的通知加上紅框，其他本機工作區的通知改成靛藍色，其餘通知不變。通知文字也都依介面語言顯示，更新提示改稱「Navide」而不是「Agent-Team」，閒置回收的通知也改正為請你點分格上的「點擊以續接」卡片。',
        'en-US': 'Toasts that tell you where they come from: messages from another device through Navide Cloud, or from a chat channel (Telegram, LINE and others), get a dedicated red “external” toast for 8 s, in place of the mislabeled “other workspace” one. Navide Guard toasts get a red frame, toasts from another local workspace are indigo, and every other toast is unchanged. Toast text is translated throughout, update prompts say “Navide” instead of “Agent-Team”, and the idle-reclaim toast now points at the pane’s “Click to resume” card.',
        'ja-JP': '通知の出どころがわかりやすくなりました：Navide Cloud を通じた別のデバイスや、チャットのチャンネル（Telegram、LINE など）からのメッセージは、誤って「別のワークスペース」と表示されていた通知の代わりに、専用の赤い「外部」通知で 8 秒表示されます。Navide Guard の通知には赤い枠が付き、ローカルの別のワークスペースからの通知は藍色になり、それ以外の通知は変わりません。通知の文言も日本語で表示されるようになり、アップデートの確認は「Agent-Team」ではなく「Navide」と表示し、アイドル回収の通知はペインの「クリックして再開」カードを案内するようになりました。',
      },
      {
        'zh-TW': 'Windows 與 Linux 修正：在終端機按住 Ctrl 點檔案路徑就能開啟（macOS 仍是 Cmd），也認得 C:\\ 這類 Windows 路徑。可以拖曳標題列上的工作區名稱來移動視窗。外掛視圖在最大化、還原或全螢幕後會跟著視窗大小。結束確認視窗的標題是「Navide」，不再是「agent-team」；Linux 上的最大化按鈕也不會再停在「還原」。在 Windows 上，以反斜線路徑開啟 Plan 會開到正確的 Plan。',
        'en-US': 'Windows and Linux fixes: Ctrl+click on a file path in the terminal opens it (Cmd+click on macOS), and Windows paths such as C:\\… are recognised. The window can be dragged by the workspace name in the title bar. Plugin views keep the window’s size after maximize, restore or full screen. The quit prompts are titled “Navide” instead of “agent-team”, and on Linux the maximize button no longer gets stuck on “Restore”. On Windows, a plan opened by a backslash path opens the right plan.',
        'ja-JP': 'Windows と Linux の修正：ターミナルでファイルのパスを Ctrl+クリックすると開けるようになり（macOS は Cmd+クリック）、C:\\… のような Windows のパスも認識します。タイトルバーのワークスペース名をドラッグしてウィンドウを動かせます。プラグインのビューは、最大化、元に戻す、フルスクリーンのあともウィンドウの大きさに合わせます。終了の確認の題名は「agent-team」ではなく「Navide」になり、Linux では最大化ボタンが「元に戻す」のまま残らなくなりました。Windows では、バックスラッシュのパスで開いた Plan が正しく開きます。',
      },
      {
        'zh-TW': '安全性加強：分格連到 Navide MCP 的憑證不再出現在命令列（`ps` 對這台電腦上的每個帳號都看得到），改放在只有你能讀的檔案或環境變數裡。在規則編輯器封鎖的裝置，伺服器停止提供規則時仍然會被拒絕。跨裝置訊息要先通過簽章驗證才會記入防重送紀錄，訊息通道也不再接受配對訊息；配對只能在帳號視窗完成。已使用時間簽章（sig2）的裝置，若訊息缺少或附上無效的時間簽章，改為拒收（不再退回舊版簽章）；從未使用時間簽章的裝置照舊。若是兩台機器時鐘差距過大，帳號視窗會說明對方那台快或慢了幾分鐘。',
        'en-US': 'Security hardening: a pane’s credential for Navide’s MCP server is no longer in its command line, where ps shows it to every account on the computer; it is in a file only you can read, or in the environment. A device blocked in the policy editor stays refused when the server stops serving the policy. A cross-device message goes into the replay record only after its signature verifies, and the message channel no longer carries pairing; pairing is done only in the account window. A device that signs with the time signature (sig2) now has messages without a usable one refused instead of falling back to the older signature; devices that have never used it behave as before. When the cause is clock skew, the account window says whether the other machine is ahead or behind, and by how many minutes.',
        'ja-JP': 'セキュリティの強化：ペインが Navide の MCP サーバーに接続するための認証情報はコマンドラインに含まれなくなりました（コマンドラインは ps でこのコンピューターのすべてのアカウントから見えます）。代わりに本人だけが読めるファイルか環境変数に入ります。ルールの編集画面でブロックしたデバイスは、サーバーがルールを提供しなくなっても拒否されたままです。デバイス間のメッセージは署名を確認してから再送防止の記録に入り、メッセージのチャンネルではペアリングを扱わなくなりました。ペアリングはアカウント画面でのみ行えます。時刻署名（sig2）を使っているデバイスから、時刻署名がないか無効なメッセージが届いた場合は、旧形式の署名に戻さずに受信を拒否するようになりました。時刻署名を使ったことのないデバイスはこれまでどおりです。原因が時刻のずれの場合は、相手のマシンが何分進んでいるか遅れているかをアカウント画面で説明します。',
      },
      {
        'zh-TW': 'Plan：Plan 視圖現在也會算出太大、無法放進一頁清單的 Plan 中「待你」的待辦。Agent 的 plan_list 和 plan_read 遇到 Navide 回應逾時會自動重試一次；Navide 沒有開啟時，錯誤訊息會請 agent 先開啟 Navide 再重試。Agent 現在可以用 plan_add_todo 在既有的 Plan 文件新增待辦，畫面同步顯示。',
        'en-US': 'Plans: the Plans view now counts “for you” todos for a plan too big for one page of the list. An agent’s plan_list and plan_read retry once when Navide’s answer times out, and when Navide is not open the error tells the agent to open it and retry. Agents can now add todos to an existing plan with plan_add_todo; the new row appears in the Plan view.',
        'ja-JP': 'Plan：一覧の 1 ページに収まらない大きな Plan でも、Plan ビューが「あなたの対応待ち」の ToDo を数えるようになりました。エージェントの plan_list と plan_read は、Navide の応答がタイムアウトしたときに一度だけ再試行し、Navide が開いていないときは、Navide を開いてから再試行するようエラーで伝えます。エージェントは plan_add_todo で既存の Plan に ToDo を追加できるようになり、追加した行は Plan ビューにすぐ表示されます。',
      },
    ],
  },
  {
    version: '0.2.22',
    title: {
      'zh-TW': '設定頁全面整理、語音朗讀通知、頻道聊天不再卡在「仍在執行」',
      'en-US': 'A Tidier Settings Window, Spoken Notices, and Channel Chats No Longer Stuck on “Still Running”',
      'ja-JP': '設定画面を全面的に整理、音声による通知の読み上げ、チャンネルのチャットが「実行中」で止まらなくなりました',
    },
    highlights: [
      {
        'zh-TW': '設定頁全面整理：狀態徽章、鍵盤快速鍵和分析頁面中，停用的按鈕文字清楚可讀，鍵盤快速鍵改用圖示並附上看得到的說明，每頁只留一個主要按鈕，日文的文字也不會再被截斷。版面、CLI agent 和 CLI 擴充頁面也一併整理：圖示一致、控制項對齊，停用的控制項看得出來，推送標籤改成「推送開啟／推送已關／無推送通道」，分頁名稱縮短為「Navide 做的修改」，分析頁面的按鈕對比更清楚，日文也不會再有單獨掉到下一行的字。帳號、憑證和安全性頁面也重新排版：支援多帳號的 CLI 排在前面並顯示完整 email，較長的說明收進「詳細說明」，憑證頁用分段切換在發現與清單之間切換，安全性頁的 CLI 分兩欄列出，範圍列標成「適用範圍」，每個 CLI 的縮寫也不再重複，側欄的「CLI Agents」改為「CLI 代理」。',
        'en-US': 'A tidier Settings window: on the status badges, keyboard shortcuts and analyzer pages, disabled buttons stay readable, keyboard shortcuts use icons with a visible legend instead of emoji, each page has one primary button, and Japanese text is no longer cut off. The layout, CLI agents and CLI extensions pages are tidied up as well: consistent icons and aligned controls, disabled controls you can see, push badges that read “Push on / Push off / No push channel”, a shorter “What Navide changes” tab, better contrast on the analyzer buttons, and Japanese lines that no longer leave a lone character on the next line. The accounts, credentials and security pages are laid out again too: CLIs with several accounts come first with full email addresses, long explanations fold under “Details”, Credentials switches between findings and inventory with a segmented control, Security lists the CLIs in two columns with scope rows labelled “Applies to”, and every CLI has its own distinct initials.',
        'ja-JP': '設定画面を全面的に整理：ステータスバッジ、キーボードショートカット、分析のページでは、無効なボタンの文字も読みやすくなり、キーボードショートカットは絵文字の代わりにアイコンと見える凡例で表示し、各ページの主ボタンは一つになり、日本語の文字が切れることもなくなりました。レイアウト、CLI エージェント、CLI 拡張機能のページも整えました。アイコンをそろえて操作部品の位置を合わせ、無効な操作部品も見分けられるようにし、プッシュの表示を「プッシュ有効／プッシュ無効／プッシュ非対応」に、タブ名を「Navide による変更」に短くし、分析ページのボタンのコントラストを改善し、日本語で一文字だけ次の行に送られることもなくなりました。アカウント、認証情報、セキュリティのページも整理しました。複数アカウントに対応した CLI を先頭に完全なメールアドレスで表示し、長い説明は「詳細」に折りたたみ、認証情報ではセグメント切り替えで検出結果と一覧を切り替え、セキュリティでは CLI を 2 列に並べて「適用範囲」の行を見出し付きにし、CLI の略称も重複しなくなりました。日本語の改行位置もさらに自然になりました。',
      },
      {
        'zh-TW': '語音朗讀：標上 🔊 的分格完成時，Navide 會用系統聲音念出「<分格> 完成了」，需要你回答時念「<分格> 需要你回答」。在分格標題列點 🔊 就能標記；按 Esc 或語音輸入快速鍵會立刻停止。預設關閉，到設定 › 語音輸入 › 語音朗讀開啟「朗讀回覆」。「語音模型」一列會顯示建議的聲音（中文是美佳（Premium））是否已安裝，按「下載」會打開 macOS 系統設定的「輔助使用 › 朗讀內容」下載。',
        'en-US': 'Read aloud: when a pane marked 🔊 finishes or needs your answer, Navide speaks a short notice in the system voice — “<pane> is done” or “<pane> needs your answer”. Click 🔊 in a pane’s title bar to mark it; Esc or the voice input shortcut stops speech at once. It is off by default: turn on “Read replies aloud” in Settings › Voice Input › Read aloud. The “Voice model” row shows whether the recommended voice (Ava (Premium) for English) is installed, and Download opens Accessibility › Spoken Content in macOS System Settings to get it.',
        'ja-JP': '読み上げ：🔊 を付けたペインが完了したり回答を求めたりすると、Navide がシステムの音声で「<pane> が完了しました」「<pane> があなたの回答を待っています」と短く読み上げます。ペインのタイトルバーの 🔊 をクリックして付け、Esc か音声入力のショートカットですぐに止められます。既定ではオフなので、設定 › 音声入力 › 読み上げ で「返信を読み上げる」をオンにしてください。「音声モデル」の行で推奨の音声（日本語は Kyoko (Enhanced)）がインストール済みかを確認でき、「ダウンロード」を押すと macOS のシステム設定の「アクセシビリティ › 読み上げコンテンツ」が開きます。',
      },
      {
        'zh-TW': 'Telegram 等頻道聊天：Claude 在閒置時自動壓縮對話後，聊天不會再一直停在「⏳ 仍在執行」。綁定頻道的分格用完 Claude 額度時，聊天會收到一次通知並附上重置時間；這則請求會先保留，重置後的回覆照樣會送到聊天。Claude 把一則回覆拆成兩行紀錄時，聊天也不會再多收到一則空白的「（分格回合結束，沒有文字輸出）」。資料夾名稱含有 token 字樣（例如「Token仲介平台」）的檔案，現在可以當附件傳到聊天，不會再被誤判成金鑰。',
        'en-US': 'Telegram and other channel chats: a chat no longer stays on “⏳ still running” after Claude compacts an idle conversation. When a pane bound to a chat hits its Claude usage limit, the chat is told once, with the reset time; the request stays open, so the reply after the reset still arrives there. When Claude splits one reply into two transcript lines, the chat no longer gets an extra empty “pane turn ended with no text output” reply. A file in a folder whose name mentions “token” can now be sent as a chat attachment instead of being refused as a secret.',
        'ja-JP': 'Telegram などのチャンネルのチャット：Claude がアイドル中の会話を自動で圧縮したあとも、チャットが「⏳ 実行中」のまま止まらなくなりました。チャットに紐づいたペインが Claude の使用量の上限に達すると、チャットにリセット時刻つきで一度だけ通知します。リクエストは保留されたままなので、リセット後の返信もそのチャットに届きます。Claude が一つの返信を記録の二行に分けたときに、空の「ペインのターンが終了、テキスト出力なし」という返信が余分に届くこともなくなりました。フォルダー名に token を含むファイルも、秘密情報と誤判定されずにチャットへ添付できるようになりました。',
      },
      {
        'zh-TW': '帳號清單的「全部改為跟隨」和切換帳號，現在也能找到在問題開著時被重建的分格，不會再把它當成不見了。每個分格的「跟隨帳號切換」開關移到帳號彈出視窗的最上方；分格標頭的 🔗 按鈕已移除，只有固定帳號的分格會在標頭顯示 📌。',
        'en-US': '“Make all follow” and account switching in the account list now find a pane that was rebuilt while the question was open, instead of reporting it missing. Each pane’s “Follow account switch” toggle now sits at the top of the account popover; the 🔗 button in the pane header is gone, and the header shows 📌 only when a pane is pinned.',
        'ja-JP': 'アカウント一覧の「すべて追従にする」とアカウントの切り替えは、確認を開いている間に作り直されたペインも見つけられるようになり、見つからないと報告しなくなりました。ペインごとの「アカウント切り替えに追従」のスイッチはアカウントのポップオーバーの一番上に移りました。ペインのヘッダーの 🔗 ボタンはなくなり、📌 は固定したペインのヘッダーにだけ表示されます。',
      },
      {
        'zh-TW': 'CLI 安裝提示的「不要再詢問」勾選框現在一定會出現並記住你的選擇，Codex 的安裝提示不會再一直跳出來。偵測結果不確定時也不會再當成沒安裝，所以用 nvm 或 shell 啟動較慢時，已經裝好的 CLI 不會再跳出安裝提示。',
        'en-US': 'The “Stop asking” box on the CLI install prompt now always shows up and is saved, so the Codex install prompt stops coming back. An uncertain detection result no longer counts as “not installed”, so a CLI that is already installed — common with nvm or a slow shell — no longer gets the install prompt.',
        'ja-JP': 'CLI のインストール確認にある「今後確認しない」のチェックボックスが必ず表示され、選択が保存されるようになりました。Codex のインストール確認が何度も出ることはなくなります。検出結果がはっきりしないときに「未インストール」と扱うこともなくなったため、nvm を使っていたりシェルの起動が遅かったりしても、インストール済みの CLI でインストールの確認が出ることはなくなりました。',
      },
      {
        'zh-TW': '狀態列的後端彈出視窗（標題、連線狀態、重新啟動／啟動／停止）和流程進度標籤（階段 N / M、已完成／已中止）現在會依介面語言顯示，不再出現英文。',
        'en-US': 'The status bar’s backend popover (title, connection state, Restart/Start/Stop) and pipeline pill (Stage N / M, completed/aborted) are now translated in Traditional Chinese and Japanese.',
        'ja-JP': 'ステータスバーのバックエンドのポップオーバー（タイトル、接続状態、再起動／開始／停止）とパイプラインの進行状況（ステージ N / M、完了／中止）が日本語で表示されるようになり、英語のままにならなくなりました。',
      },
      {
        'zh-TW': '分格在儲存庫的子資料夾裡工作時，Plan 和 pipeline 也能正常運作。',
        'en-US': 'Plans and pipelines work correctly when a pane works in a subfolder of a repository.',
        'ja-JP': 'ペインがリポジトリのサブフォルダーで作業しているときも、Plan とパイプラインが正しく動作するようになりました。',
      },
    ],
  },
  {
    version: '0.2.21',
    title: {
      'zh-TW': '點一下就切換所有分格的帳號、Guard 可放行信任的指令、配對失敗會說原因',
      'en-US': 'One Click Switches Every Pane’s Account, Trusted Commands in Navide Guard, and Pairing Failures That Say Why',
      'ja-JP': 'ワンクリックで全ペインのアカウントを切り替え、Navide Guard で信頼するコマンドを許可、ペアリング失敗の理由を表示',
    },
    highlights: [
      {
        'zh-TW': '點一下就切換帳號：在分格帳號徽章的帳號清單點另一個 Claude 帳號，所有跟隨中的分格下一回合就改用新帳號，不用重開，每個帳號也只要登入一次。新開的分格預設跟隨；想讓某個分格留在原帳號，按帳號徽章旁的圖釘把它固定（會在該帳號的資料夾重開一次並接續對話），再按一次就改回跟隨。0.2.20 的「切換 Claude 帳號時，固定帳號的分格一起換」照舊只管固定的分格：開啟時，切換後會列出這些分格讓你選要不要一起換；跟隨中的分格不用這個設定就會跟著換。升級前就在帳號資料夾裡執行的分格會維持固定，在帳號清單按「全部改為跟隨」就會跟著切換（每個分格重開一次並接續對話，正在執行的會先問你）。',
        'en-US': 'One click switches accounts: click another Claude account in a pane’s account badge list, and every following pane uses it from its next turn — no restart, and one sign-in per account. New panes follow by default. To keep a pane on its account, fix it with the pin beside its account badge (it reopens once in that account’s own folder and picks up its conversation); click again to make it follow. 0.2.20’s “Move pinned panes along when switching Claude accounts” still covers only fixed panes: when on, a switch lists them so you can choose which move too; following panes move without it. Panes that were already running in an account folder before the update stay fixed until you choose “Make all follow” in the account list (each reopens once and picks up its conversation; one that is working is asked about first).',
        'ja-JP': 'ワンクリックでアカウントを切り替え：ペインのアカウントバッジの一覧で別の Claude アカウントをクリックすると、追従中のペインはすべて次のターンから新しいアカウントを使います。再起動は不要で、サインインもアカウントごとに一度だけです。新しいペインは既定で追従します。ペインを元のアカウントのままにしたいときは、アカウントバッジの横のピンで固定します（そのアカウントの専用フォルダーで一度開き直し、会話を続けます）。もう一度押すと追従に戻ります。0.2.20 の「Claude アカウントの切り替え時に、固定したペインも一緒に切り替える」はこれまでどおり固定したペインだけが対象で、オンにすると切り替え後にそれらのペインが一覧に並び、一緒に切り替えるかを選べます。追従中のペインはこの設定がなくても切り替わります。アップデート前からアカウントのフォルダーで動いていたペインは固定のままなので、アカウント一覧の「すべて追従にする」を選ぶと切り替えに追従します（各ペインは一度開き直して会話を続け、実行中のペインは先に確認します）。',
      },
      {
        'zh-TW': 'Navide Guard：在收過外部內容的分格，你可以用比對整條指令的萬用字元樣式（例如 python3 -c *）放行信任的指令，不必每次確認。Guard 看不懂的特殊寫法一律交給你確認；因此在這類分格上，find -exec … \\; 這類寫法可能會多問你一次。',
        'en-US': 'Navide Guard: on a pane that has received external content, an allow pattern that matches the whole command with wildcards (for example python3 -c *) now lets a command you trust run without asking each time. Anything written in a way Guard cannot read is always left for you to confirm, so on such a pane a command like find -exec … \\; may ask you once more.',
        'ja-JP': 'Navide Guard：外部の内容を受け取ったペインでも、コマンド全体に一致するワイルドカードの許可パターン（例：python3 -c *）で、信頼するコマンドを毎回確認せずに実行できるようになりました。Guard が読み取れない特殊な書き方は必ずあなたの確認に回すため、そのようなペインでは find -exec … \\; のような書き方で一度多く確認されることがあります。',
      },
      {
        'zh-TW': '跨裝置配對被拒時會馬上結束，並說明原因和下一步，不會再一直顯示「等待回應」到逾時。等待中的配對可以按「取消請求」；配對還在進行時再按「配對」，會告訴你大約還要等幾分鐘。',
        'en-US': 'A refused cross-device pairing now ends at once and says why and what to do next, instead of showing “waiting” until it times out. A pairing that is waiting can be cancelled with “Cancel request”, and pressing Pair while one is still in progress tells you about how many minutes are left.',
        'ja-JP': 'デバイス間ペアリングが拒否されると、タイムアウトまで「応答待ち」のままになることはなくなり、すぐに終了して理由と次にすることを表示します。待機中のペアリングは「リクエストを取り消す」で取り消せます。ペアリングの進行中にもう一度「ペアリング」を押すと、あと何分ほどかかるかを表示します。',
      },
      {
        'zh-TW': 'Windows 與 Linux：在 Windows 的終端機可以用 Ctrl+V 貼上，Windows 與 Linux 也可以用 Ctrl+Shift+V。在 Claude Code 這類自己處理滑鼠的程式裡按右鍵，不會再貼上兩次；要開 Navide 的複製／貼上選單，請按 Shift＋右鍵。設定 → 鍵盤快速鍵裡的應用程式選單按鍵，也改成顯示 Windows 與 Linux 實際使用的 Ctrl 組合鍵。',
        'en-US': 'Windows and Linux: Ctrl+V pastes in the terminal on Windows, and Ctrl+Shift+V pastes on Windows and Linux. Right-clicking inside a program that handles the mouse itself, such as Claude Code, no longer pastes twice; Shift+right-click opens Navide’s Copy/Paste menu. Settings → Keyboard Shortcuts now lists the application menu with the Ctrl keys Windows and Linux actually use.',
        'ja-JP': 'Windows と Linux：Windows のターミナルで Ctrl+V で貼り付けられるようになり、Windows と Linux では Ctrl+Shift+V でも貼り付けられます。Claude Code のようにマウスを自分で扱うプログラムで右クリックしても、二重に貼り付けられることはなくなりました。Navide のコピー／貼り付けメニューは Shift＋右クリックで開きます。設定 → キーボードショートカットのアプリケーションメニューも、Windows と Linux で実際に使う Ctrl の組み合わせで表示されます。',
      },
      {
        'zh-TW': '其他修正：開著多個工作區視窗時，結束到一半被取消，下次啟動不會少開視窗；原本在已拔除螢幕上的視窗會回到主螢幕。Git 面板和檔案總管的右鍵子選單靠近邊緣時會改往左或往下開，不再被切掉。分格標頭的頻道選單會把已連到其他視窗分格的聊天標成「已連接」，不能重複選。Navide 關閉期間到期的單次排程，重新啟動補跑時不會送出兩次。切換帳號的對話框在狀態文字很長時不再超出畫面，額度用完的帳號改用灰色顯示。設定的狀態徽章、鍵盤快速鍵和分析頁面的版面也整理過。',
        'en-US': 'Also fixed: with several workspace windows open, a quit that was cancelled part-way no longer leaves windows out of the next launch, and a window saved on a display that is no longer connected comes back on the main display. Right-click submenus in the Git panel and the file explorer open to the left or below near an edge instead of being cut off. The channel menu in a pane header marks a chat connected to a pane in another window as connected, so it cannot be picked twice. A one-time schedule that came due while Navide was closed is no longer sent twice when it is caught up after a restart. The account switch dialog no longer runs off screen when a status is long, and out-of-quota accounts are shown in grey. The status badges, keyboard shortcuts and analyzer pages in Settings are tidied up too.',
        'ja-JP': 'その他の修正：複数のワークスペースウィンドウを開いているときに終了が途中で取り消されても、次回の起動でウィンドウが欠けなくなりました。接続されていないディスプレイに保存されていたウィンドウはメインディスプレイに戻ります。Git パネルとファイルエクスプローラーの右クリックのサブメニューは、端に近いと左または下に開き、切れなくなりました。ペインのヘッダーのチャンネルメニューでは、別のウィンドウのペインに接続しているチャットが「接続中」と表示され、重ねて選べなくなりました。Navide を閉じている間に期限が来た一回限りのスケジュールが、再起動後の追い上げで二度送られることはなくなりました。アカウント切り替えのダイアログは長い状態表示で画面からはみ出さなくなり、使用量を使い切ったアカウントは灰色で表示されます。設定のステータスバッジ、キーボードショートカット、分析のページのレイアウトも整えました。',
      },
    ],
  },
  {
    version: '0.2.20',
    title: {
      'zh-TW': '看得見的便利功能、帳號登入自動修復、更可靠的跨裝置配對',
      'en-US': 'Convenience Features You Can See, Sign-in Auto-Repair, and Sturdier Cross-Device Pairing',
      'ja-JP': '見える便利機能、ログイン自動修復、より確かなデバイス間ペアリング',
    },
    highlights: [
      {
        'zh-TW': '新增「便利功能與 Navide 對你電腦的修改」（設定 → Agent 資產 → 擴充）：Navide 只在你允許的便利功能需要時，才會寫入自己資料夾以外的地方，例如 ~/.claude 或 ~/.codex。每次寫入都會在公告面板通知你，並在總覽留下紀錄與備份位置。每一項都能個別關閉，關閉時會先備份、再移除 Navide 加上去的內容；你自己刪掉的項目，Navide 不會再自動加回去，想要時按「重新允許」即可。升級前已經在用的功能維持開啟。',
        'en-US': 'New “Convenience features and what Navide changes on your computer” (Settings → Agent Assets → Extensions): Navide writes outside its own folder, such as ~/.claude or ~/.codex, only when a convenience feature you allowed needs it. Every write is announced in the Announcements panel and logged in the overview with where its backup is. Each feature can be turned off on its own; turning one off backs up first, then removes what Navide added. Anything you delete yourself is not added back — choose “Allow again” when you want it. Features you were already using stay on after the update.',
        'ja-JP': '「便利機能と Navide があなたのコンピューターに加えた変更」を追加しました（設定 → エージェント資産 → 拡張機能）。Navide は、許可された便利機能が必要とするときにだけ、~/.claude や ~/.codex など Navide のフォルダー外に書き込みます。書き込みは毎回お知らせパネルで通知され、一覧に記録とバックアップの場所が残ります。機能ごとにオフにでき、オフにするとバックアップを取ってから Navide が追加した内容を取り除きます。自分で削除したものは再び自動で追加されません。必要になったら「再度許可」を選んでください。アップデート前から使っていた機能はオンのままです。',
      },
      {
        'zh-TW': 'Navide 的 hook 改由分格自己帶著：Claude、Codex、Copilot 分格啟動時各自帶入 Navide 的 hook，不再寫進 ~/.claude/settings.json、~/.codex/config.toml 這類共用設定檔。舊版寫進去的項目，會在啟動時備份後收回並通知你，不會跑兩次。也因此，在 Navide 外直接開的 Claude 不再帶有 Navide 的 hook（包含 Navide Guard）。',
        'en-US': 'Navide’s hooks now travel with each pane: Claude, Codex and Copilot panes bring Navide’s hooks along when they start, instead of Navide writing them into shared files such as ~/.claude/settings.json or ~/.codex/config.toml. Entries an older version wrote there are backed up and taken back at startup, with a notice, so nothing runs twice. As a result, Claude started outside Navide no longer carries Navide’s hooks, Navide Guard included.',
        'ja-JP': 'Navide の hook はペインが持ち運ぶようになりました。Claude、Codex、Copilot のペインは起動時にそれぞれ Navide の hook を読み込み、~/.claude/settings.json や ~/.codex/config.toml などの共有設定ファイルには書き込みません。旧バージョンが書き込んだ項目は、起動時にバックアップしてから取り除き、お知らせで伝えるので、二重に動くことはありません。そのため、Navide の外で起動した Claude には Navide の hook（Navide Guard を含む）は付きません。',
      },
      {
        'zh-TW': '「帳號登入自動修復」預設開啟：切換帳號後如果 CLI 目前的登入不見了，Navide 會還原你選的帳號，避免分格啟動時變成未登入。如果你是在 Navide 外換成另一個帳號，Navide 不會蓋掉它，而是問你要「保留目前的登入」還是切回原帳號；在 Navide 外登出，Navide 只會告訴你，不會自動幫你登回。這一項可在便利功能總覽關閉，關閉後 Navide 完全不碰 CLI 目前的登入。另外，你在分格內完成的 Codex 登入，如果這台電腦還沒有 Codex 登入，會成為整台電腦的 Codex 登入（同樣可關閉）。',
        'en-US': '“Account sign-in auto-repair” is on by default: when a CLI’s live sign-in goes missing after an account switch, Navide restores the account you chose so panes do not start signed out. If you switched to another account outside Navide, Navide does not overwrite it — it asks whether to keep the current sign-in or switch back; if you signed out outside Navide, it tells you and does not sign you back in. Turn it off in the convenience overview and Navide leaves the CLI’s live sign-in alone entirely. Also, a Codex sign-in you make inside a pane becomes this computer’s Codex sign-in when there is none yet (this can be turned off too).',
        'ja-JP': '「アカウントのログイン自動修復」は既定でオンです。アカウント切り替え後に CLI の現在のログインが失われた場合、選んだアカウントを Navide が復元し、ペインが未ログインで起動しないようにします。Navide の外で別のアカウントに切り替えていた場合は上書きせず、今のログインを残すか元に戻すかを尋ねます。Navide の外でログアウトした場合は知らせるだけで、自動でログインし直すことはしません。便利機能の一覧でオフにすると、Navide は CLI の現在のログインに一切触れません。また、このコンピューターにまだ Codex のログインがない場合、ペイン内で行った Codex のログインがコンピューター全体の Codex のログインになります（これもオフにできます）。',
      },
      {
        'zh-TW': '新增「切換 Claude 帳號時，固定帳號的分格一起換」（設定 → 一般，預設關閉）：開啟後，切換 Claude 帳號時會列出還在用原帳號的分格，勾選的分格會改用新帳號重新開啟並接續原本的對話。原帳號和額度用完的分格會預先勾好，忙碌中的分格會等它做完，不會被打斷；額度用完的分格旁邊也會出現「換帳號 ›」按鈕。',
        'en-US': 'New “Move pinned panes along when switching Claude accounts” (Settings → General, off by default): when on, switching Claude accounts lists the panes still on their own account, and the ones you tick reopen on the new account and pick up their conversation. Panes on the old account and panes out of quota come pre-ticked, a busy pane is waited for rather than interrupted, and a pane out of quota gets a “Switch account ›” button.',
        'ja-JP': '「Claude アカウントの切り替え時に、固定したペインも一緒に切り替える」を追加しました（設定 → 一般、既定はオフ）。オンにすると、Claude アカウントを切り替えるときに元のアカウントのままのペインが一覧に並び、チェックしたペインは新しいアカウントで開き直して会話を再開します。元のアカウントのペインと使用量を使い切ったペインはあらかじめチェックされ、作業中のペインは中断せず終わるまで待ちます。使用量を使い切ったペインには「アカウントを切り替え ›」ボタンが表示されます。',
      },
      {
        'zh-TW': '跨裝置配對更可靠：配對紀錄改存成這台電腦上的加密檔，不再受 macOS 鑰匙圈長度限制，重新啟動後也不會再壞掉，可配對的裝置數也不再只有十幾台。從 0.2.19 升級時會自動搬過去，配對都保留，不需要在每台電腦重建或重新配對。只有少數 Mac 的紀錄在 0.2.19 已經存壞：如果帳號視窗的「需要你處理」出現「從受損的配對紀錄中救回」，比對指紋後按「核准」就好；如果顯示「Navide Cloud 已停止」、配對資料損毀，請按「重新開始」→「確定，清除並重新開始」，再從兩端重新配對其他裝置。',
        'en-US': 'Sturdier cross-device pairing: the pairing record is now an encrypted file on this computer, so it no longer outgrows the macOS Keychain, no longer breaks after a restart, and is no longer capped at a dozen or so devices. Updating from 0.2.19 moves it over automatically with every pairing kept — there is nothing to rebuild or re-pair on each computer. Only a few Macs whose record 0.2.19 had already saved cut off need a step: if “Needs you” in the account window shows a device “recovered from a damaged pairing record”, compare the fingerprint and choose Approve; if it says Navide Cloud is stopped because the pairing record is damaged, choose “Start over” → “Yes, erase and start over”, then pair each other device again from both ends.',
        'ja-JP': 'デバイス間ペアリングがより確かになりました。ペアリング記録はこのコンピューター上の暗号化ファイルになり、macOS のキーチェーンの長さ制限を超えたり再起動後に壊れたりすることはなくなり、ペアリングできるデバイス数の十数台という上限もなくなりました。0.2.19 からのアップデートでは自動で移行され、ペアリングはすべて残るので、各コンピューターで作り直したりペアリングし直したりする必要はありません。0.2.19 の時点ですでに記録が途中で切れて保存されていた一部の Mac だけ操作が必要です。アカウント画面の「確認が必要」に「破損したペアリング記録から復元しました」と出たら、フィンガープリントを照合して「承認」を選んでください。ペアリング記録が破損して Navide Cloud が止まっていると表示された場合は、「最初からやり直す」→「はい、消去してやり直す」を選び、ほかのデバイスと両側からペアリングし直してください。',
      },
      {
        'zh-TW': 'Navide Cloud：伺服器支援時，「設定 → Navide Cloud」會分成「同步／分享／裝置」，你可以在 Plans 按「分享連結」把計畫或報告分享成唯讀連結（內容先在這台電腦加密），並在「分享」分頁複製、延長、換新或撤銷；伺服器還不支援時，畫面和 0.2.19 一樣。同步多了「版本記錄」，可以還原到上一版。登出時會一併撤銷這台裝置在伺服器上的登入；被其他裝置撤銷或密碼變更時，會告訴你原因。',
        'en-US': 'Navide Cloud: when the server supports it, Settings → Navide Cloud splits into Sync / Share / Devices, the Plans view’s “Share link” turns a plan or report into a read-only link (the content is encrypted on this computer first), and the Share tab lets you copy, extend, renew or revoke links; until then the page is the same as in 0.2.19. Sync gains a Version history that can restore the previous version. Signing out also revokes this device’s sign-in on the server, and a session ended from another device or by a password change tells you why.',
        'ja-JP': 'Navide Cloud：サーバーが対応している場合、「設定 → Navide Cloud」が「同期／共有／デバイス」に分かれます。Plans の「共有リンク」で計画やレポートを読み取り専用のリンクにでき（内容は先にこのコンピューターで暗号化）、「共有」タブでコピー・延長・新しいリンクへの切り替え・取り消しができます。サーバーがまだ対応していないときは 0.2.19 と同じ画面です。同期には「バージョン履歴」が加わり、前のバージョンに戻せます。ログアウトするとサーバー上のこのデバイスのログインも取り消され、別のデバイスからの取り消しやパスワード変更でセッションが終わったときは理由が表示されます。',
      },
      {
        'zh-TW': '傳給剛接續對話的分格的訊息，會等 CLI 真的啟動後才送，不會再被吃掉或誤報已送達；送出但無法確認的訊息會標成「未確認」，不提供重送，以免同一件事做兩次。設定側欄也重新整理：「憑證與金鑰」和「擴充」移到「Agent 資產」，「Navide 外掛」與「Navide 市集」有了自己的分組。',
        'en-US': 'Messages to a pane that is just resuming its conversation now wait until the CLI has really started, so they are no longer lost or reported delivered when they were not; one that went out but could not be confirmed is marked unconfirmed, without Resend, so the work does not run twice. The Settings sidebar is regrouped too: Credentials & keys and Extensions move under Agent Assets, and Navide Plugins and Navide Marketplace get their own group.',
        'ja-JP': '会話を再開したばかりのペインへのメッセージは、CLI が実際に起動するまで待ってから送るようになり、消えたり、届いていないのに配信済みと表示されたりしなくなりました。送信したものの確認できなかったメッセージは「未確認」と表示され、同じ作業が二重に走らないよう再送ボタンは出ません。設定のサイドバーも整理し、「認証情報とキー」と「拡張機能」は「エージェント資産」へ移り、「Navide プラグイン」と「Navide マーケットプレイス」は独自のグループになりました。',
      },
    ],
  },
  {
    version: '0.2.19',
    title: {
      'zh-TW': 'CLI 擴充一覽、不再遺失的最近工作區、資源限制',
      'en-US': 'CLI Extensions at a Glance, a Recent List That Keeps Everything, and Resource Limits',
      'ja-JP': 'CLI 拡張の一覧、消えなくなった最近のワークスペース、リソース制限',
    },
    highlights: [
      {
        'zh-TW': '新增「設定 → CLI 擴充」：列出每個 AI CLI 自己安裝的 CLI 擴充——Claude plugin 與 Claude mod、Codex plugin 與 hook，還有 Copilot、Droid、Cursor、Qwen、opencode、Kilo、Pi 等——以及每一項的執行等級（文字資產、子程序，或在 CLI 程序內執行的程式碼）、能碰到什麼（執行指令、連網、攔截工具呼叫……），還有 CLI 執行前會不會先詢問。Navide 自己裝的 hook 會特別標出。這一頁只讀，不會安裝、啟用或修改任何東西；agent 也能用 cli_extensions_list 查詢名稱與中繼資料。',
        'en-US': 'New Settings → CLI Extensions lists the CLI extensions each AI CLI installed for itself — Claude plugins and mods, Codex plugins and hooks, plus Copilot, Droid, Cursor, Qwen, opencode, Kilo, Pi and more — with each one’s execution tier (text assets, a subprocess, or code running inside the CLI’s own process), what it can reach (running commands, the network, intercepting tool calls…), and whether the CLI asks before running it. Hooks Navide installed are marked. The page only reads: it never installs, enables or changes anything. Agents can query the names and metadata with cli_extensions_list.',
        'ja-JP': '「設定 → CLI 拡張」を追加しました。各 AI CLI が自分でインストールした CLI 拡張（Claude の plugin と mod、Codex の plugin と hook、さらに Copilot、Droid、Cursor、Qwen、opencode、Kilo、Pi など）を一覧にし、それぞれの実行レベル（テキスト資産、サブプロセス、CLI のプロセス内で動くコード）、触れられる範囲（コマンド実行、ネットワーク、ツール呼び出しへの介入など）、CLI が実行前に確認するかどうかを示します。Navide がインストールした hook には印が付きます。このページは読み取るだけで、インストール・有効化・変更は行いません。エージェントも cli_extensions_list で名前とメタデータを照会できます。',
      },
      {
        'zh-TW': '名稱整理：Navide 自己的外掛一律叫「Navide 外掛」，上架的地方叫「Navide 市集」，跟各家 CLI 自己的 CLI 擴充分開。設定側欄的「整合」改名為「Agent 資產」（MCP、技能、Prompt 技能、記憶），「憑證與金鑰」移到「帳號與代理」，「Navide 外掛」與「Navide 市集」移到「系統」。用舊名稱搜尋設定也找得到。',
        'en-US': 'Clearer names: Navide’s own plugins are now always “Navide plugins”, published in the “Navide Marketplace”, and kept apart from each AI CLI’s own CLI extensions. In the Settings sidebar, Integrations is now Agent Assets (MCP, skills, prompts, memory), Credentials & keys moved to Accounts & Agents, and Navide Plugins and Navide Marketplace moved to System. Searching Settings by the old names still finds them.',
        'ja-JP': '名称を整理しました。Navide 自身のプラグインは「Navide プラグイン」、公開の場は「Navide マーケットプレイス」に統一し、各 AI CLI の CLI 拡張と区別します。設定のサイドバーでは「連携」が「エージェント資産」（MCP、スキル、プロンプト、メモリ）になり、「認証情報とキー」は「アカウントとエージェント」へ、「Navide プラグイン」と「Navide マーケットプレイス」は「システム」へ移りました。旧名称で設定を検索しても見つかります。',
      },
      {
        'zh-TW': '「最近」的工作區會一直保留到你自己移除，不會再只留 20 筆、把天天在用的專案擠掉。已開啟與已釘選的排在最上面，其他每次顯示 10 筆、按「顯示更多」看下去，搜尋框會找遍全部紀錄；找不到的資料夾會標示出來但不會消失。保留上限在「設定 → 一般」調整，預設 1000 筆，也可以不設上限，已開啟與已釘選的永遠不會被移除。',
        'en-US': 'Recent now keeps every workspace until you remove it, instead of keeping 20 and pushing out the projects you use every day. Open and pinned workspaces sit on top, the rest show ten at a time with "show more", and the search box looks through the whole history; folders that are missing are marked, not dropped. Set the limit in Settings → General: 1000 by default, or none, and open or pinned workspaces are never removed.',
        'ja-JP': '「最近」のワークスペースは、自分で削除するまで残るようになりました。20 件までしか残らず、毎日使うプロジェクトが押し出されることはもうありません。開いているものとピン留めしたものが上にまとまり、残りは 10 件ずつ「さらに表示」で見られ、検索ボックスは全履歴を探します。見つからないフォルダーは印が付くだけで消えません。上限は「設定 → 一般」で変更でき、既定は 1000 件、上限なしも選べます。開いているものとピン留めしたものは削除されません。',
      },
      {
        'zh-TW': '新增「設定 → 一般 → 資源限制」，每一項在你調整前都維持原本的行為：限制新分格跑測試時的 worker 數、列出已關閉的分格留下還在跑的伺服器並一鍵停止、讓聚焦中但好幾小時沒動的分格也被回收（點一下就能接續）、自我優化逾時後過一段時間收掉它的分格；macOS 上還能直接打開 Spotlight 的隱私權設定，把建置輸出排除在索引外。',
        'en-US': 'New Settings → General → Resource limits, each leaving things as they were until you change it: cap the test workers new panes use, list servers that closed panes left running and stop one with a click, let a focused pane untouched for hours be reclaimed too (one click resumes it), and reclaim a timed-out self-evolution run’s pane after a grace period. On macOS a button opens Spotlight’s privacy settings so you can keep build output out of the index.',
        'ja-JP': '「設定 → 一般 → リソース制限」を追加しました。どの項目も変更するまでは従来どおりです。新しいペインのテスト worker 数の上限、閉じたペインが残したまま動いているサーバーの一覧とワンクリック停止、フォーカス中でも何時間も操作のないペインの回収（クリックで再開）、タイムアウトした自己改善のペインを猶予後に回収。macOS では Spotlight のプライバシー設定を開くボタンから、ビルド出力をインデックスの対象外にできます。',
      },
      {
        'zh-TW': '關掉的分格不會再留下還在跑的 CLI 程序：結束失敗會被察覺並補清，重新接回的分格也找得到原本的程序，關閉 Navide 時讓 Claude 有時間正常結束，逾時的指令會連同子程序一起停止；App 關閉期間錯過的排程，補跑時不會再重複執行兩次。分格上的聊天室標籤改顯示綁定的聊天室名稱；工作區標題上的 ✦ 徽章只顯示狀態，設定改從標題的「⋯」選單或右鍵選單打開。',
        'en-US': 'Closed panes no longer leave CLI processes running: a failed kill is noticed and cleaned up, a reattached pane’s processes are still found, quitting Navide gives Claude time to shut down cleanly, and a timed-out command stops along with its children; a schedule that missed runs while the app was closed no longer fires twice when it catches up. The chat chip on a pane now shows the bound chat’s name, and the ✦ badge on a workspace heading only shows status; open its settings from the heading’s ⋯ menu or right-click menu.',
        'ja-JP': '閉じたペインが CLI のプロセスを残さなくなりました。終了の失敗を検知して後片付けし、再接続したペインのプロセスも見つけ、Navide の終了時は Claude が正常に終了する時間を確保し、タイムアウトしたコマンドは子プロセスごと止めます。アプリを閉じている間に実行されなかったスケジュールが、後から追いつくときに 2 回実行されることもなくなりました。ペインのチャットのラベルには紐づいたチャットの名前が表示されます。ワークスペース見出しの ✦ バッジは状態の表示だけになり、設定は見出しの「⋯」メニューか右クリックメニューから開きます。',
      },
      {
        'zh-TW': '更安全：Navide 不會再覆寫讀不懂的 Claude settings.json、不會再把檔案搬進你的家目錄、不會再讓 Codex 的 config.toml 越長越大、不會把你自己的 Cursor 技能藏起來不讓 git 看到、搬移舊資料時會保留真正的對話紀錄檔，也補上 Cursor 技能清單的路徑漏洞；從分格裡啟動 Navide 時，也不會再把你的家目錄誤當成專案（技能與 MCP 設定都已修正）。',
        'en-US': 'Safer: Navide no longer overwrites a Claude settings.json it cannot read, no longer moves files into your home folder, stops growing Codex’s config.toml, no longer hides your own Cursor skills from git, keeps the real session file when migrating old data, and closes a path issue in the Cursor skills manifest. When Navide is started from inside a pane, it no longer mistakes your home folder for a project (fixed in skills and MCP wiring).',
        'ja-JP': 'より安全に：Navide は読み取れない Claude の settings.json を上書きしなくなり、ホームフォルダーにファイルを移動しなくなり、Codex の config.toml が増え続けることもなくなりました。自分の Cursor スキルを git から隠すこともなく、古いデータの移行時は本来のセッションファイルを残し、Cursor スキルの一覧ファイルのパスの問題も修正しました。ペインの中から Navide を起動しても、ホームフォルダーをプロジェクトと取り違えなくなりました（スキルと MCP の設定の両方を修正）。',
      },
      {
        'zh-TW': 'Navide 的程式碼庫搬到 GitHub 的 Navide-dev/Navide，更新的備援來源與「說明」選單的連結都已指向新位置，更新仍優先走下載鏡像。Plans 的圖表改用 mermaid 12，版面與配色維持原樣；Electron、fastapi、anthropic、websockets 等相依套件也一併更新。',
        'en-US': 'Navide’s repository moved to Navide-dev/Navide on GitHub; the update fallback and the Help menu’s links point there, and updates still come from the download mirror first. Plans diagrams now use mermaid 12 with the same layout and colours, and Electron, fastapi, anthropic, websockets and other dependencies are updated.',
        'ja-JP': 'Navide のリポジトリは GitHub の Navide-dev/Navide に移りました。アップデートの予備の取得先と「ヘルプ」メニューのリンクは新しい場所を指し、アップデートは引き続きダウンロードミラーを優先します。Plans の図は mermaid 12 になり、レイアウトと配色はそのままです。Electron、fastapi、anthropic、websockets などの依存関係も更新しました。',
      },
    ],
  },
  {
    version: '0.2.18',
    title: {
      'zh-TW': '雲端同步先經你核准、聊天室報告卡與 PDF、Windows 修正',
      'en-US': 'Cloud Sync You Approve, Report Cards and PDFs in Chats, and Windows Fixes',
      'ja-JP': 'クラウド同期は承認してから反映、チャットのレポートカードと PDF、Windows の修正',
    },
    highlights: [
      {
        'zh-TW': '其他裝置同步過來、會在這台電腦執行的內容——新的或有變更的 MCP server、skill、prompt——會先暫停，在「設定 → 同步」列出完整內容（指令、參數、檔案、哪些可執行、改了什麼），你核准後才寫入；大型 skill 會先下載到隔離區給你檢視。匯入設定包的預覽也會完整顯示每一項。',
        'en-US': 'What another device syncs that would run on this computer — a new or changed MCP server, skill or prompt — now waits in Settings → Sync, shown in full (command, args, files, which are executable, what changed), and lands only once you approve it. A large skill is downloaded into a holding area for you to review first. A settings-bundle import previews every item in full too.',
        'ja-JP': '別のデバイスから同期され、このコンピューターで実行される内容（新規または変更された MCP サーバー・スキル・プロンプト）は、いったん保留され、「設定 → 同期」に全内容（コマンド、引数、ファイル、実行可能なもの、変更点）が表示されます。承認してはじめて反映されます。大きなスキルは先に隔離領域へダウンロードして確認できます。設定パックの取り込みプレビューも各項目を全文表示します。',
      },
      {
        'zh-TW': '同步更安全：舊版紀錄被重送時不會把項目倒回舊版；prompt 與 MCP 參數看起來含有密鑰時會告訴你在哪裡（不顯示內容、不阻擋）；同步區會顯示正在同步的帳號，「立即同步」後列出每一類的結果，存檔後也會自動上傳。記憶（CLAUDE.md 等指示檔）不再雲端同步，本機與雲端既有的檔案都不會被動到。',
        'en-US': 'Safer sync: a replayed older record can no longer roll an item back; prompts and MCP args that look like they hold a secret are flagged with where, never what, and nothing is blocked; the Sync section names the account it syncs with, lists each scope’s result after Sync now, and sends a save up shortly after you make it. Memory (CLAUDE.md and other instruction files) is no longer synced; local files and copies already in the cloud are left as they are.',
        'ja-JP': '同期がより安全に：古い記録が再送されても項目が古い版に戻らなくなりました。プロンプトや MCP の引数に秘密情報らしきものがあると、場所だけを知らせます（内容は表示せず、ブロックもしません）。同期セクションには同期先のアカウントが表示され、「今すぐ同期」の後に種類ごとの結果が並び、保存した変更も自動でアップロードされます。メモリ（CLAUDE.md などの指示ファイル）はクラウド同期の対象外になりました。ローカルのファイルとクラウド上の既存のコピーはそのまま残ります。',
      },
      {
        'zh-TW': '新增「設定 → 憑證與金鑰」：掃描這台電腦的 git 憑證來源、gh／glab 帳號、SSH 金鑰與鑰匙圈項目，標出 remote URL 內含 token、金鑰沒有 passphrase、token 以明文存放這類風險。它不顯示任何值，也不修改任何東西；在安全的情況下會附上可複製的修正指令。agent 也能透過 MCP 查詢名稱與發現項目。',
        'en-US': 'New Settings → Credentials & keys scans this computer’s git credential sources, gh and glab accounts, SSH keys and keychain items, and flags risks such as a token inside a remote URL, a key without a passphrase, or a token kept in plain text. It never shows a value and never changes anything; where it is safe, a finding comes with a fix command you can copy. Agents can query the names and findings over MCP.',
        'ja-JP': '「設定 → 認証情報とキー」を追加しました。このコンピューターの git 認証情報の取得元、gh／glab のアカウント、SSH キー、キーチェーンの項目をスキャンし、remote URL に含まれたトークン、パスフレーズのないキー、平文で保存されたトークンといったリスクを示します。値は一切表示せず、何も変更しません。安全な場合は、コピーして使える修正コマンドを添えます。エージェントも MCP で名前と検出項目を照会できます。',
      },
      {
        'zh-TW': '聊天室：分格傳出的 HTML 檔會轉成 A4 PDF，每個附件都附上一張報告卡（標題與一句摘要），你回覆報告卡時分格會知道你指的是哪份報告；很長的回覆改成一則預覽加上完整內容的 Markdown 檔。「設定 → Channels」會列出每個 bot 的聊天室與綁定的分格，可以跳過去、多選解除綁定、清掉分格已不存在的綁定。',
        'en-US': 'Chats: an HTML file a pane sends arrives as an A4 PDF, every attachment comes with a report card (a title and a one-line summary), and replying to a card tells the pane which report you mean. A very long reply arrives as one preview plus the whole text as a Markdown file. Settings → Channels lists each bot’s chats and bound panes, so you can jump to a pane, unbind several at once, and clear bindings whose pane is gone.',
        'ja-JP': 'チャット：ペインが送る HTML ファイルは A4 の PDF になり、すべての添付にレポートカード（タイトルと一行の要約）が付きます。カードに返信すると、どのレポートの話かがペインに伝わります。長い返信は 1 件のプレビューと全文の Markdown ファイルで届きます。「設定 → Channels」では bot ごとにチャットと紐づいたペインが一覧でき、ペインへの移動、まとめての紐づけ解除、ペインがなくなった紐づけの削除ができます。',
      },
      {
        'zh-TW': '分格現在可以把工作區外的檔案、隱藏檔，以及你拖進 Navide 的檔案傳回聊天室；但 ~/.ssh、~/.aws、GitHub CLI、GnuPG、Kubernetes、Docker、鑰匙圈、各 CLI 的登入檔與 Navide 自己的資料，在每個平台上都一律不傳。',
        'en-US': 'A pane can now send files from outside its workspace, hidden files, and files you dragged into Navide; ~/.ssh, ~/.aws, the GitHub CLI, GnuPG, Kubernetes, Docker, keyrings, the CLIs’ sign-in files and Navide’s own data are still never sent, on every platform.',
        'ja-JP': 'ペインはワークスペース外のファイル、隠しファイル、Navide にドラッグしたファイルもチャットへ送れるようになりました。ただし ~/.ssh、~/.aws、GitHub CLI、GnuPG、Kubernetes、Docker、キーリング、各 CLI のログインファイル、Navide 自身のデータは、どのプラットフォームでも送りません。',
      },
      {
        'zh-TW': '給 agent：開啟工作區會等新視窗準備好再回報，視窗還沒好時開分格會立刻告知而不是卡住，「~/」路徑也會展開；新增 cli_reclaim_agent 收掉已完成的分格。排程執行的自我優化不會再停下來問問題，閒置太久會被提醒並一定回報。開分格時的記憶體提醒只計算真的在執行的分格。分格一輪結束後，cli_get_status 會正確回報已完成，不會再停在進行中；排隊的訊息也不會因此多等最多 2 分鐘。',
        'en-US': 'For agents: opening a workspace waits until its window is ready, opening a pane before then says so at once instead of hanging, and a "~/" path is expanded; cli_reclaim_agent releases a finished pane. Scheduled self-evolution runs no longer stop to ask a question, are nudged when idle too long and always report back. The memory advisory when opening a pane counts only panes that are actually running. Once a pane finishes a turn, cli_get_status now reports it as finished instead of leaving it in progress, and queued messages no longer wait up to 2 minutes extra because of it.',
        'ja-JP': 'エージェント向け：ワークスペースを開くとウィンドウの準備ができるまで待ってから応答し、準備前にペインを開こうとするとすぐにそう伝えて止まらなくなりました。「~/」のパスも展開されます。完了したペインを片付ける cli_reclaim_agent を追加しました。スケジュール実行の自己改善は質問で止まらなくなり、長く停止すると促され、必ず報告します。ペインを開くときのメモリの注意は、実際に動いているペインだけを数えます。ペインのターンが終わると cli_get_status は正しく完了と報告し、実行中のままにならなくなりました。そのせいでキュー内のメッセージが最大 2 分余計に待つこともなくなりました。',
      },
      {
        'zh-TW': '被「…」截斷的文字，滑鼠移上去就能看到完整內容。Windows：同步來的 skill 不能再透過磁碟機路徑、替代資料流或裝置名稱把檔案寫到 skill 以外的地方，「~」開頭的工作區路徑也能正確對應。',
        'en-US': 'Text cut off with "…" shows in full on hover. Windows: a synced skill can no longer place files outside itself through drive paths, alternate data streams or device names, and a workspace path starting with "~" now matches the same folder.',
        'ja-JP': '「…」で切れた文字は、マウスを重ねると全文が表示されます。Windows：同期されたスキルが、ドライブパス・代替データストリーム・デバイス名を使ってスキル外にファイルを書き込めなくなりました。「~」で始まるワークスペースのパスも正しく同じフォルダーを指します。',
      },
    ],
  },
  {
    version: '0.2.17',
    title: {
      'zh-TW': '修正後端自行停止、畫面卡在「connecting…」',
      'en-US': 'Fixes for a Backend That Stopped Itself and a Window Stuck on "connecting…"',
      'ja-JP': 'バックエンドが自ら停止し、画面が「connecting…」のまま止まる問題を修正',
    },
    highlights: [
      {
        'zh-TW': '電腦很忙、分格很多時，後端偶爾會誤以為 Navide 已經關閉而自行停止，畫面就一直停在「connecting…」。現在查不到 Navide 時只會略過這一次檢查，不會再自行停止。',
        'en-US': 'With a busy machine and many panes, the backend could mistake a momentary lookup failure for Navide having quit and stop itself, leaving the window on "connecting…". A failed lookup is now skipped, never taken as Navide being gone.',
        'ja-JP': 'マシンが混雑しペインが多いとき、バックエンドが一時的な確認の失敗を Navide の終了と取り違えて自ら停止し、画面が「connecting…」のままになることがありました。確認に失敗しても今回は見送るだけになり、停止しなくなりました。',
      },
      {
        'zh-TW': '後端關閉時最多等 3 秒，不會再被分格掛著的連線卡住；視窗連續重連 3 次失敗後，會向 Navide 確認後端是否換了位置並改連過去。',
        'en-US': 'The backend now waits at most 3 seconds to shut down, so connections held open by panes can no longer keep it hanging, and after 3 failed reconnects the window asks Navide where the backend is now and follows it.',
        'ja-JP': 'バックエンドの終了待ちは最大 3 秒になり、ペインが保持する接続で止まらなくなりました。再接続に 3 回失敗すると、ウィンドウが Navide にバックエンドの現在の場所を確認して接続し直します。',
      },
      {
        'zh-TW': '後端的啟動、當掉、自動重啟都會寫進 main.log，方便追查；側欄工作區標題上的自我優化徽章縮小成只顯示 ✦，狀態用顏色區分，滑鼠移上去看說明。',
        'en-US': 'Backend start, crash and automatic restarts are now written to main.log for troubleshooting, and the self-evolution badge on a sidebar workspace heading is just ✦, coloured by state, with the details on hover.',
        'ja-JP': 'バックエンドの起動・クラッシュ・自動再起動が main.log に記録されるようになりました。サイドバーのワークスペース見出しにある自己進化バッジは ✦ だけになり、状態は色で示し、詳細はマウスを重ねると表示されます。',
      },
    ],
  },
  {
    version: '0.2.16',
    title: {
      'zh-TW': 'Pipeline 畫布編輯器、在聊天室收發檔案、重開後自動接回工作中的分格',
      'en-US': 'A Pipeline Canvas Editor, Files in Chats, and Panes That Pick Up Where They Left Off',
      'ja-JP': 'Pipeline キャンバスエディター、チャットでのファイル送受信、再起動後に作業中のペインを自動で再開',
    },
    highlights: [
      {
        'zh-TW': 'Pipeline Manager 改成整個視窗的工作區，每條 pipeline 都能用泳道或自由畫布編輯：把角色拖進同一欄並行、拖到新欄接續，加入核准關卡、設定退回重做的迴圈與次數上限，釘住某一步沿用上次的產出，或從任一步重跑。執行中每個檢視都會顯示進度，有關卡在等你核准時會提示，按「前往核准」直接過去。角色分頁也能編輯這個角色在步驟裡顯示的設定欄位。',
        'en-US': 'The Pipeline Manager is now a full-window workspace where every pipeline can be edited as swimlanes or on a free canvas: drag roles into a column to run them side by side or into a new one to follow on, add approval gates, set a reject loop and how many times it may retry, pin a step to reuse its last output, or rerun from any step. A running pipeline shows its progress in every view, and a gate waiting on you is flagged with a direct Review. The Roles tab can now edit the settings fields a role shows in a step.',
        'ja-JP': 'Pipeline Manager がウィンドウ全体のワークスペースになり、各パイプラインをスイムレーンまたは自由なキャンバスで編集できます。ロールを同じ列にドラッグすると並列に、新しい列にドラッグすると順番に実行され、承認ゲートの追加、差し戻しループと再試行回数の設定、ステップを固定して前回の出力を再利用、任意のステップからの再実行ができます。実行中はどの表示でも進捗が見え、承認待ちのゲートがあると知らせて「確認する」で直接移動できます。ロールタブでは、ステップに表示される設定項目も編集できます。',
      },
      {
        'zh-TW': '聊天室可以傳檔案了：在 Telegram、Discord、Slack 傳給分格的檔案與圖片會先下載，分格會知道檔案放在哪裡；分格回覆時也能把檔案傳回聊天室，但只限工作區內或剛收到的檔案，不會送出隱藏檔和放憑證的檔案（0.2.18 起可以傳隱藏檔）；檔案內容不會檢查。單檔上限 20 MB；其他平台會回覆「此平台尚不支援媒體」，文字照常送達。在 Telegram、Discord 用「回覆」某則訊息時，分格也會看到被回覆的原文（只引用你信任的發言者）。',
        'en-US': 'Chats can carry files: files and pictures sent to a pane from Telegram, Discord or Slack are downloaded first and the pane is told where they are, and a pane can send files back in its reply, limited to its workspace or the files it just received, never hidden files or files that hold credentials (hidden files can be sent from 0.2.18); the contents of files are not checked. Each file can be up to 20 MB; other platforms reply that media is not supported yet and still deliver the text. Replying to a message in Telegram or Discord now shows the pane the message you replied to, quoted only from senders you trust.',
        'ja-JP': 'チャットでファイルを送受信できるようになりました。Telegram・Discord・Slack からペインに送ったファイルや画像は先にダウンロードされ、保存場所がペインに伝わります。ペインも返信でファイルを送り返せますが、ワークスペース内のファイルか受け取ったファイルに限られ、隠しファイルと認証情報を保存するファイルは送りません（0.2.18 からは隠しファイルも送れます）。ファイルの内容は確認しません。1 ファイル 20 MB まで。その他のプラットフォームでは「このプラットフォームはまだメディアに対応していません」と返し、テキストは通常どおり届きます。Telegram と Discord で特定のメッセージに「返信」すると、返信元の原文もペインに届きます（信頼する送信者のみ引用）。',
      },
      {
        'zh-TW': '重開 Navide 後，原本正在跑回合、或停在權限詢問與提問上的分格，以及等它們回報的母分格，會自動接回（最多 6 個）。接回後不會自己繼續，要按「繼續」或由母分格下令；母分格會收到哪些子分格被中斷的通知。沒接回的會標示「重開時工作中」，點一下就能接回。不想要可以在「設定 → 一般」關閉。',
        'en-US': 'After Navide restarts, panes that were running a turn or waiting on a permission prompt or a question, plus the parent panes waiting on their reports, come back by themselves (up to 6). None of them continues on its own: press Continue or let the parent say so, and each parent is told which of its panes were interrupted. Panes left closed are marked "Working at restart" and resume with a click. Turn this off in Settings → General.',
        'ja-JP': 'Navide を再起動すると、ターンの実行中や権限の確認・質問で待っていたペインと、その報告を待つ親ペインが自動で戻ります（最大 6 個）。戻ったペインが勝手に続きを始めることはなく、「続行」を押すか親ペインの指示で再開します。親ペインには、どの子ペインが中断されたかが通知されます。戻らなかったペインには「再起動時に作業中」と表示され、クリックで再開できます。「設定 → 一般」でオフにできます。',
      },
      {
        'zh-TW': 'Claude 帳號可以各自在自己的設定資料夾登入一次，不同分格就能同時用不同帳號：從額度徽章選新分格要用的帳號，或按「繼續」把單一個分格換到另一個帳號接著對話，其他分格不受影響；這些帳號的額度也能各自讀取。登入過期時新分格會改用目前的帳號並提示重新登入；刪除帳號會一併清掉它的登入，還有分格在用時會先擋下並告訴你幾個。',
        'en-US': 'Each Claude account can sign in once inside its own settings folder, so different panes can run on different accounts at the same time: pick the account new panes start on from the quota badge, or press Continue to move one pane onto another account and carry on its conversation, leaving the rest alone. These accounts each get their own quota reading. When such a login expires, new panes fall back to the current account and you are offered to sign in again; deleting an account removes its login too, and is held back, with a count, while panes still use it.',
        'ja-JP': 'Claude アカウントごとに専用の設定フォルダーで一度ログインしておくと、ペインごとに別のアカウントを同時に使えます。クォータバッジで新しいペインが使うアカウントを選ぶか、「続行」で 1 つのペインだけを別のアカウントに移して会話を続けられ、ほかのペインには影響しません。これらのアカウントはそれぞれのクォータも読み取れます。ログインが期限切れになると新しいペインは現在のアカウントに戻り、再ログインを案内します。アカウントを削除するとそのログインも消え、まだ使っているペインがある間は件数を示して削除を止めます。',
      },
      {
        'zh-TW': '新增工作區「自我優化」（預設關閉）：從側欄工作區標題的徽章開啟面板並啟用後，Navide 每天依你設定的時間開一個分格檢查這個 repo，在獨立的 worktree 修正小錯誤、逐一 commit 回本機主分支（不會 push），新功能與取捨則寫成提案；每天次數、時間與 token 預算都有上限，每一步都會通知你。',
        'en-US': 'New per-workspace Self-evolution, off by default: open its panel from the badge on the workspace heading in the sidebar and turn it on, and at the time you choose each day Navide opens a pane that checks the repository, fixes small bugs in a separate worktree and commits each fix to the local main branch (never pushing), and writes new features and trade-offs up as proposals instead. Runs per day, time and token budget are all capped, and you are told about every step.',
        'ja-JP': 'ワークスペースごとの「自己改善」を追加しました（既定はオフ）。サイドバーのワークスペース見出しのバッジからパネルを開いて有効にすると、毎日指定した時刻に Navide がペインを開いてリポジトリを確認し、小さなバグを別の worktree で修正して 1 件ずつローカルのメインブランチにコミットします（push はしません）。新機能や判断が必要なものは提案として残します。1 日の回数・時間・トークン予算には上限があり、各ステップは通知されます。',
      },
      {
        'zh-TW': '給 agent 的新能力：agent 可以替其他分格回答權限詢問與選單（高風險的仍由 Navide Guard 擋下，每次回答都會記錄）、在工作完成後收掉子分格，從 agent 開啟工作區也不再逾時。',
        'en-US': 'For agents: an agent can now answer another pane’s permission prompt or menu (Navide Guard still blocks high-risk ones, and every answer is recorded), release its finished child panes, and opening a workspace from an agent no longer times out.',
        'ja-JP': 'エージェント向け：エージェントがほかのペインの権限確認やメニューに回答できるようになりました（高リスクのものは引き続き Navide Guard がブロックし、回答はすべて記録されます）。作業が終わった子ペインの片付けもでき、エージェントからワークスペースを開いてもタイムアウトしなくなりました。',
      },
      {
        'zh-TW': '其他：主視窗畫面意外掛掉時會自動重新載入並接回分格，不再留下一片空白、分格最後被清掉；分頁標籤顯示「執行中／總數」；重開不再把其他工作區的分頁群組塞進目前的工作區；「設定 → Prompt 技能」可以拖曳排序 skill；送到另一台裝置的訊息一定會回報結果，不再一直停在排隊中；Windows 上不再重建已經正確的共用連結。',
        'en-US': 'Also: a main window whose page crashes reloads itself and reconnects its panes, instead of staying blank until the panes are cleared; stage tabs show running / total panes; a restart no longer files other workspaces’ tab groups into the one on screen; skills can be dragged into order in Settings → Prompts; a message sent to another device always reports how it ended instead of sitting on queued; and Windows no longer rebuilds shared links that are already correct.',
        'ja-JP': 'そのほか：メインウィンドウの画面が予期せず落ちても自動で再読み込みしてペインに再接続し、真っ白なままペインが消えることはなくなりました。タブに「実行中 / 合計」のペイン数を表示します。再起動時にほかのワークスペースのタブグループが表示中のワークスペースに入り込まなくなりました。「設定 → プロンプト」でスキルをドラッグして並べ替えられます。別のデバイスに送ったメッセージは必ず結果が返り、「待機中」のまま止まらなくなりました。Windows で正しく張られている共有リンクを作り直さなくなりました。',
      },
    ],
  },
  {
    version: '0.2.15',
    title: {
      'zh-TW': '首次使用導覽、一鍵建立 Telegram bot、內嵌 AI 面板成為正式分格',
      'en-US': 'A First-Run Tour, One-Step Telegram Bots, and Embedded AI Panels That Act Like Panes',
      'ja-JP': 'はじめてのツアー、Telegram ボットのワンステップ作成、内蔵 AI パネルがペインと同じように',
    },
    highlights: [
      {
        'zh-TW': '首次安裝後，導覽會用一個小提示框指著真正的按鈕，一次只請你做一件事：在 Welcome 挑工作區資料夾、按 + 開出第一個 Agent、在分格裡下第一個指令。導覽期間其他地方會蓋上灰色遮罩，誤點不會中斷導覽；提示框會一直留著，等你做完，或按「下一個」跳過這一步。',
        'en-US': 'After a fresh install, a small bubble points at the real control and asks for one thing at a time: pick a workspace folder on Welcome, press + to open your first agent, and give it a first instruction in its pane. A grey mask covers the rest of the window so a stray click cannot end the tour, and each bubble stays until you have done its step or press Next to skip it.',
        'ja-JP': '初回インストール後、小さな吹き出しが実際のボタンを指し、一度に 1 つだけ操作をお願いします。Welcome でワークスペースのフォルダーを選び、+ で最初のエージェントを開き、ペインで最初の指示を出します。ツアー中はほかの部分がグレーのマスクで覆われ、誤ってクリックしてもツアーは終わりません。吹き出しは、その手順を終えるか「次へ」でスキップするまで表示されたままです。',
      },
      {
        'zh-TW': '接著陪你試一次讓 agent 互相合作：打 @ 選另一個分格叫它做事，或把一個分格拖進另一個帶入對話脈絡。最後一步一定會出現：把滑鼠停在額度徽章上看帳號與剩餘額度，需要時直接切換帳號；徽章還沒出現時，提示框會指著它之後出現的位置，按「完成」才結束。',
        'en-US': 'Then it has you try agents working together: type @ to pick another pane and hand it a task, or drag one pane into another to bring its conversation along. The last step always comes: rest the pointer on the quota badge to see the account and what is left, with a switch right there. Before the badge appears, the bubble points at where it will show, and the tour ends only when you press Done.',
        'ja-JP': '続いて、エージェント同士の連携を試します。@ でほかのペインを選んで作業を頼むか、ペインを別のペインにドラッグして会話の文脈を渡します。最後の手順は必ず表示されます。クォータバッジにマウスを重ねるとアカウントと残量が表示され、その場で切り替えられます。バッジがまだ表示されていないときは、表示される位置を吹き出しが指し、「完了」を押すまでツアーは終わりません。',
      },
      {
        'zh-TW': '「設定 → Channels」新增 bot 一步完成：驗證憑證、啟動、開啟綁定引導，憑證被平台接受才會保留。已開啟 Bot Management Mode 的 Telegram bot 還能直接「建立新 bot」，在 Telegram 按下建立後 Navide 自動加入。',
        'en-US': 'Adding a bot in Settings → Channels now checks its credential, starts it and opens its link guide in one go, keeping it only once the platform accepts it. A Telegram bot with Bot Management Mode on can also "Create a new bot": confirm it in Telegram and Navide adds it for you.',
        'ja-JP': '「設定 → Channels」でのボット追加が一度で完了します。認証情報を確認して起動し、リンクガイドを開き、プラットフォームが受け入れた場合のみ保存します。Bot Management Mode を有効にした Telegram ボットからは「新しいボットを作成」もでき、Telegram で作成すると Navide が自動で追加します。',
      },
      {
        'zh-TW': 'Pipeline Manager、Plan、Git、Editor 視窗裡的 AI 面板會記錄歷史、可以收其他分格的訊息，並標示自己在哪個視窗；關閉視窗會一併結束面板，重開 Navide 後會接續原本的對話。',
        'en-US': 'The AI panel in the Pipeline Manager, Plan, Git and Editor windows keeps its history, can receive messages from other panes, and shows which window it lives in. Closing the window ends its panel, and it picks up its session again after Navide restarts.',
        'ja-JP': 'Pipeline Manager・Plan・Git・Editor ウィンドウの AI パネルが履歴を記録し、他のペインからメッセージを受け取れ、どのウィンドウにあるかを表示します。ウィンドウを閉じるとパネルも終了し、Navide を再起動すると元のセッションを再開します。',
      },
      {
        'zh-TW': 'Plans 直接讀寫計畫檔，大型計畫庫載入更快；每次存取仍由 Navide 授權，Execution Policy 照常生效。「設定 → 擴充套件」會列出 Plans，並揭露每個擴充套件宣告會讀寫的檔案範圍。',
        'en-US': 'Plans reads and writes plan files directly, so large libraries load faster, while Navide still authorizes every access and Execution Policy keeps applying. Settings → Extensions now lists Plans and shows the files each extension declares it reads and writes.',
        'ja-JP': 'Plans が計画ファイルを直接読み書きするようになり、大きなライブラリの読み込みが速くなりました。各アクセスは引き続き Navide が承認し、Execution Policy も適用されます。「設定 → 拡張機能」に Plans が表示され、各拡張機能が読み書きを宣言したファイル範囲も確認できます。',
      },
      {
        'zh-TW': '聊天室：在已綁定的 Telegram、Discord、Slack 聊天室輸入 /menu，就能用按鈕把這個分格的提示詞與 skill 送給它；斷線 5 秒就重連（原本 30 秒）；確認按鈕在電腦上回答、被新提問取代、回合結束或逾時後會標示原因並收起，不會再按出「這個確認已失效」。',
        'en-US': 'Chats: type /menu in a bound Telegram, Discord or Slack chat to send the pane one of its prompts or skills with a button. A dropped connection retries after 5 s instead of 30 s, and a confirmation answered at the computer, replaced by a newer one, outlived by its turn or timed out says why and drops its buttons, instead of answering "this confirmation has expired".',
        'ja-JP': 'チャット：バインド済みの Telegram・Discord・Slack のチャットで /menu と入力すると、そのペインのプロンプトやスキルをボタンで送れます。切断後 5 秒で再接続します（以前は 30 秒）。コンピューターで回答された、新しい確認に置き換えられた、ターンが終わった、または期限切れになった確認は理由を表示してボタンを外し、「この確認は無効です」と返すことはなくなりました。',
      },
      {
        'zh-TW': '其他：排程會跟著重建的分格走，目標一直不在會自動停用並通知你；某個工作區的 Plans 後端停止時會跳出通知並說明怎麼恢復；結束 Navide 時若被取消，後端與插件會自動回復；結束 Navide 時關閉終端機不再卡住、CPU 飆到 100%；CLI 自行結束時，它啟動的子行程（例如 MCP server）會一併清掉；Windows 傳給 Claude 分格的中文與多行訊息不再亂碼（#147）；Git 狀態讀取失敗或被截斷時不再假裝乾淨（#144）；修補多個相依套件的安全性弱點。',
        'en-US': 'Also: schedules follow a rebuilt pane and turn off with a notice when their target stays gone; you are told when a workspace’s Plans backend stops, and how to bring it back; a quit that gets cancelled brings the backend and extensions back; quitting no longer hangs at 100% CPU while closing terminals; a CLI that exits on its own no longer leaves its child processes, such as MCP servers, running; on Windows, Chinese and multi-line messages reach Claude panes intact (#147); Git no longer shows a failed or truncated status as clean (#144); and several dependency security advisories are patched.',
        'ja-JP': 'そのほか：スケジュールは再構築されたペインに追従し、対象が見つからない状態が続くと通知して停止します。ワークスペースの Plans バックエンドが停止すると、通知で復旧方法をお知らせします。終了がキャンセルされた場合は、バックエンドと拡張機能が自動で元に戻ります。終了時にターミナルを閉じる処理で止まって CPU が 100% になることはなくなりました。CLI が自分で終了したとき、起動した子プロセス（MCP サーバーなど）も片付けられます。Windows で Claude ペインに送る中国語や複数行のメッセージが文字化けしなくなり（#147）、Git の状態読み取りが失敗または打ち切られてもクリーンと表示しなくなりました（#144）。依存パッケージのセキュリティ勧告にも対応しました。',
      },
    ],
    note: {
      'zh-TW': '已經用過 Navide 的人不會自動看到導覽，只有全新安裝才會出現；隨時可以按「略過導覽」整段結束。想再看一次（Welcome 畫面也可以）：輔助說明 → 首次使用導覽…',
      'en-US': 'Existing installs never get the tour on their own — only a fresh install does — and Skip tour ends it at any point. To see it again, even from Welcome: Help → First-Run Tour…',
      'ja-JP': 'すでに Navide を使っている環境では自動で表示されず、新規インストール時のみ表示されます。「ツアーをスキップ」でいつでも終了できます。もう一度見るには（Welcome 画面からも可）：ヘルプ → はじめてのツアー…',
    },
  },
  {
    version: '0.2.14',
    title: {
      'zh-TW': '擴充套件自帶後端（沙盒）、更安全的 Windows Guard、綁定前先確認',
      'en-US': 'Sandboxed Extension Backends, a Safer Guard on Windows, and Binding That Asks First',
      'ja-JP': 'サンドボックス化された拡張機能バックエンド、Windows の Guard 強化、バインド前の確認',
    },
    highlights: [
      {
        'zh-TW': '擴充套件可以自帶後端程式，預設關閉。要在「設定 → 擴充套件」開啟並同意該版本後才會執行，且在沒有網路、只能寫自己資料夾的沙盒中運作；檔案一變動就會重新詢問。',
        'en-US': 'Extensions can ship their own backend, off by default. It runs only after you enable it in Settings → Extensions and approve that version, inside a sandbox with no network that can write only its own folder; any changed file asks again.',
        'ja-JP': '拡張機能が独自のバックエンドを同梱できるようになりました（既定ではオフ）。「設定 → 拡張機能」で有効にし、そのバージョンを承認した場合のみ、ネットワークなし・自分のフォルダーにのみ書き込めるサンドボックス内で実行されます。ファイルが変わると再度確認します。',
      },
      {
        'zh-TW': 'Windows 上的 Navide Guard 不再經過 PowerShell 啟動，被拒絕的指令不會因為逾時而被放行。',
        'en-US': 'Navide Guard on Windows no longer starts PowerShell, so a denied command can no longer slip through on a slow start.',
        'ja-JP': 'Windows の Navide Guard は PowerShell を起動しなくなり、起動が遅くても拒否したコマンドが実行されることはなくなりました。',
      },
      {
        'zh-TW': '綁定聊天室時先選聊天室，再確認要送出的內容並按「連線」；目前的選擇會清楚標示。',
        'en-US': 'Binding a chat now asks first: pick the chat, confirm what it receives, then Connect. The current choice is clearly marked.',
        'ja-JP': 'チャットのバインド時は、チャットを選んでから送信内容を確認し「接続」を押します。現在の選択がはっきり表示されます。',
      },
      {
        'zh-TW': '同一個平台可以設定多個 bot：每個 bot 有自己的白名單與配對，綁定時依 bot 分組選擇聊天室；原本的 bot 自動成為主要 bot，不用重新登入。在聊天室回答 CLI 的提問也不再卡住：答錯可以再答、下一題會接著推，直接回「1」或「yes」也算數。',
        'en-US': 'Run several bots on one platform: each bot has its own allowlist and pairing, and the bind menu groups chats by bot. Your existing bot becomes the main bot without signing in again. Answering CLI questions from a chat no longer gets stuck: a wrong answer can be retried, the next question follows, and a bare "1" or "yes" counts.',
        'ja-JP': '1 つのプラットフォームで複数のボットを使えるようになりました。ボットごとに許可リストとペアリングを持ち、バインド時はボットごとにチャットを選べます。既存のボットはメインボットとして引き継がれ、再ログインは不要です。チャットから CLI の質問に答えても止まらなくなりました。間違えても答え直せ、次の質問も続けて届き、「1」や「yes」だけでも回答になります。',
      },
      {
        'zh-TW': '其他：Marketplace 評分與檢舉、Windows 存檔與大量檔案變動不再卡住、超大專案的 Git 狀態不再卡住、Keychain 讀取更正確、中文使用者資料夾的 Windows hook 恢復正常。',
        'en-US': 'Also: Marketplace ratings and reports, no more stalls on Windows saves or file bursts, Git status no longer stalls in huge projects, Keychain reads are exact, and Windows hooks work under a non-ASCII user folder.',
        'ja-JP': 'そのほか：マーケットプレイスの評価と報告、Windows の保存や大量のファイル変更で止まらなくなりました。巨大なプロジェクトでも Git の状態表示が止まらず、キーチェーンの読み取りも正確になり、ASCII 以外の文字を含むユーザーフォルダーでも Windows のフックが動作します。',
      },
    ],
  },
  {
    version: '0.2.13',
    title: {
      'zh-TW': '擴充套件市集、Channels 雙向同步與連線監控、大型 Plan',
      'en-US': 'An Extension Marketplace, Two-Way Channels with a Monitor, and Large Plans',
      'ja-JP': '拡張機能マーケットプレイス、Channels の双方向同期と接続モニター、大きな Plan',
    },
    highlights: [
      {
        'zh-TW': '擴充套件市集上線：可以瀏覽、安裝第三方擴充套件與擴充套件包，也能為個別擴充套件開啟預覽版。開發者可以自行登入、驗證網域並發布，上架前會經過審核與密鑰掃描。navide:// 連結會在 App 內開啟擴充套件頁面，安裝一定要你確認。',
        'en-US': 'The extension Marketplace is here: browse and install third-party extensions and extension packs, and opt into pre-releases per extension. Publishers sign in, verify their domain and publish themselves, and every release is reviewed and scanned for secrets before it is listed. navide:// links open an extension\'s page in the app, and installing always asks you first.',
        'ja-JP': '拡張機能マーケットプレイスを公開しました。サードパーティの拡張機能や拡張機能パックを閲覧・インストールでき、拡張機能ごとにプレリリースも選べます。公開者は自分でサインインし、ドメインを検証して公開でき、掲載前に審査とシークレットスキャンが行われます。navide:// リンクはアプリ内で拡張機能のページを開き、インストールには必ず確認が必要です。',
      },
      {
        'zh-TW': '標題列新增 Channels 連線監控：一眼看到哪些分格綁定了聊天室，可以直接跳過去或中斷連線。',
        'en-US': 'A Channels monitor in the titlebar shows which panes are bound to a chat, and lets you jump to one or disconnect it.',
        'ja-JP': 'タイトルバーに Channels の接続モニターを追加しました。どのペインがチャットにバインドされているかを確認し、ペインへの移動や切断ができます。',
      },
      {
        'zh-TW': 'Channels 可以把綁定分格的活動同步到聊天室，聊天室的回覆也會回到分格。綁定時先選擇聊天室會收到什麼，預設「只回覆聊天室」，本機輸入不會送出；之後可隨時在分格的連接選單更改。',
        'en-US': 'Channels can mirror a bound pane\'s activity to its chat and bring replies back. When you bind, you choose what the chat receives; the default, “Chat replies only”, sends nothing typed locally. You can change it any time from the pane\'s channel menu.',
        'ja-JP': 'Channels でバインドしたペインのアクティビティをチャットに同期し、返信をペインに戻せます。バインド時にチャットが受け取る内容を選べ、既定の「チャットへの返信のみ」ではローカル入力は送信されません。ペインのチャンネルメニューからいつでも変更できます。',
      },
      {
        'zh-TW': 'Plans 可以開啟並儲存任何大小的文件，包含大量中文的 plan。',
        'en-US': 'Plans opens and saves documents of any size, including plans with a lot of CJK text.',
        'ja-JP': 'Plans で任意のサイズのドキュメントを開いて保存できます。CJK 文字の多い plan も含みます。',
      },
      {
        'zh-TW': '語音輸入在連線與模型下載完成時先暖機，第一次說話就有即時字幕；設定頁分開顯示模型與引擎狀態。',
        'en-US': 'Voice input warms up on connect and after the model downloads, so the first take shows live text; Settings shows the model and the engine as separate rows.',
        'ja-JP': '音声入力は接続時とモデルのダウンロード後に準備されるため、最初の発話からリアルタイムに文字が表示されます。設定ではモデルとエンジンの状態を分けて表示します。',
      },
      {
        'zh-TW': '修正：Git 遠端操作不再提早逾時或在輸入密碼時關閉視窗；終端機與 mini-IDE 開檔失敗會提示；分格內 Ctrl+C 恢復作用；Windows 上關閉 App 後後端會立即結束。',
        'en-US': 'Fixes: Git remote operations no longer time out early or close the password prompt; opening a file from the terminal or the mini-IDE says so when it fails; Ctrl+C works in panes again; on Windows the backend exits promptly when the app closes.',
        'ja-JP': '修正：Git のリモート操作が早すぎるタイムアウトやパスワード入力中のダイアログ終了を起こさなくなりました。ターミナルと mini-IDE でのファイルオープン失敗が通知されます。ペイン内の Ctrl+C が再び機能します。Windows でアプリ終了時にバックエンドがすぐ終了します。',
      },
    ],
  },
  {
    version: '0.2.12',
    title: {
      'zh-TW': 'Channels 一鍵連結、側欄 Free 模式、擴充套件可回滾',
      'en-US': 'One-Click Channel Linking, a Free Sidebar Mode and Extension Rollback',
      'ja-JP': 'Channels のワンクリック連携、サイドバーの Free モード、拡張機能のロールバック',
    },
    highlights: [
      {
        'zh-TW': 'Channels 連上 bot 之後，按一下就能連結你自己的聊天帳號：Telegram 私訊、加進群組或伺服器、Slack 私訊，或取得一次性代碼傳給 bot，不必再核准配對碼。代碼過期或連結失敗時，畫面會直接說明並讓你重新取得。',
        'en-US': 'Once a Channels bot is connected, link your own chat account in one click — a Telegram DM, adding the bot to a group or server, a Slack DM, or a one-time code sent to the bot — with no pairing code to approve. If the code expires or the link fails, the guide says so and lets you get a new one.',
        'ja-JP': 'Channels でボットを接続したら、ワンクリックで自分のチャットアカウントを連携できます。Telegram の DM、グループやサーバーへの追加、Slack の DM、またはボットに送るワンタイムコードに対応し、ペアリングコードの承認は不要です。コードの期限切れや連携失敗時は画面に理由が表示され、新しいコードを取得できます。',
      },
      {
        'zh-TW': '側欄新增 Workspace／Free 兩種模式：Workspace 照工作區分組，Free 把所有 agent 列成一張清單，每個 agent 自成一張線框卡片並標出所屬工作區，主區顯示全部分格。選擇會記住，已開的視窗也會即時跟著切換。',
        'en-US': 'The sidebar has two modes: Workspace groups agents by workspace, and Free lists every agent in one flat list — each in its own outlined card, labelled with its workspace — with every pane on the stage. The choice is remembered, and windows that are already open follow it live.',
        'ja-JP': 'サイドバーに Workspace／Free の 2 つのモードを追加しました。Workspace はワークスペースごとにグループ化し、Free はすべてのエージェントを 1 つのリストにまとめ、各エージェントを所属ワークスペース付きの枠線カードで表示し、すべてのペインを表示します。選択は保存され、開いている他のウィンドウにもすぐ反映されます。',
      },
      {
        'zh-TW': '「設定 → 擴充套件」可以把已安裝的擴充套件回滾到它取代的版本，失敗時會說明原因並還原畫面。',
        'en-US': 'Settings → Extensions can roll an installed extension back to the package it replaced; a failed rollback explains why and restores the view.',
        'ja-JP': '「設定 → 拡張機能」で、インストールした拡張機能を置き換え前のパッケージにロールバックできます。失敗した場合は理由が表示され、表示も元に戻ります。',
      },
      {
        'zh-TW': 'Pipeline 執行時最多只保留兩個階段的 CLI，減少記憶體占用；更新視窗的版本說明改為可讀的文字；Windows 上關閉分格更快。',
        'en-US': 'A pipeline run keeps at most two stages of CLIs alive, using less memory; the updater shows release notes as readable text; and closing a pane is faster on Windows.',
        'ja-JP': 'パイプライン実行中に保持する CLI は最大 2 ステージ分になり、メモリ使用量が減りました。アップデーターのリリースノートは読みやすいテキストで表示され、Windows ではペインを閉じる処理が速くなりました。',
      },
    ],
  },
  {
    version: '0.2.11',
    title: {
      'zh-TW': 'Channels 在安裝版可以正常使用',
      'en-US': 'Channels Works in the Installed App',
      'ja-JP': 'インストール版で Channels が使えるようになりました',
    },
    highlights: [
      {
        'zh-TW': '0.2.10 的安裝版漏掉了所有聊天平台的連接元件，設定任何聊天都會失敗；現在已補齊。',
        'en-US': 'The 0.2.10 installed app left out every chat platform’s adapter, so setting up any chat failed; they are now included.',
        'ja-JP': '0.2.10 のインストール版ではすべてのチャットプラットフォームのアダプターが欠けていたため、チャットの設定が失敗していました。現在は含まれています。',
      },
    ],
  },
  {
    version: '0.2.10',
    major: true,
    tour: [
      {
        id: 'welcome',
        prepare: { kind: 'close-settings' },
        titleKey: 'tour.v0_2_10.welcome.title',
        bodyKey: 'tour.v0_2_10.welcome.body',
      },
      {
        id: 'channels-settings',
        prepare: { kind: 'settings', tab: 'channels' },
        anchor: '[data-settings-section="channels"]',
        titleKey: 'tour.v0_2_10.channelsSettings.title',
        bodyKey: 'tour.v0_2_10.channelsSettings.body',
        missingKey: 'tour.v0_2_10.channelsSettings.missing',
      },
      {
        id: 'channels-pane',
        prepare: { kind: 'close-settings' },
        anchor: '[data-testid="channel-connect"], [data-testid="channel-chip"]',
        titleKey: 'tour.v0_2_10.channelsPane.title',
        bodyKey: 'tour.v0_2_10.channelsPane.body',
        missingKey: 'tour.v0_2_10.channelsPane.missing',
      },
      {
        id: 'voice-settings',
        prepare: { kind: 'settings', tab: 'voice' },
        anchor: '[data-settings-section="voice"]',
        titleKey: 'tour.v0_2_10.voiceSettings.title',
        bodyKey: 'tour.v0_2_10.voiceSettings.body',
        missingKey: 'tour.v0_2_10.voiceSettings.missing',
      },
      {
        id: 'voice-dictate',
        prepare: { kind: 'close-settings' },
        anchor: '.xterm-host[data-pane-id]',
        titleKey: 'tour.v0_2_10.voiceDictate.title',
        bodyKey: 'tour.v0_2_10.voiceDictate.body',
        missingKey: 'tour.v0_2_10.voiceDictate.missing',
      },
      {
        id: 'done',
        titleKey: 'tour.v0_2_10.done.title',
        bodyKey: 'tour.v0_2_10.done.body',
      },
    ],
    title: {
      'zh-TW': '從聊天軟體指揮 CLI，還能直接用說的',
      'en-US': 'Drive Your CLIs from a Chat App — or Just Talk to Them',
      'ja-JP': 'チャットアプリから CLI を操作、そして声でも',
    },
    features: [
      {
        icon: '💬',
        name: { 'zh-TW': 'Channels 聊天頻道', 'en-US': 'Channels', 'ja-JP': 'チャンネル' },
        tagline: {
          'zh-TW': '把 Telegram、Discord、Slack、飛書、釘釘、Matrix、Mattermost 或 iMessage 接到分格：在聊天室下指令，回合結束時結果回到同一個對話。',
          'en-US': 'Connect Telegram, Discord, Slack, Feishu/Lark, DingTalk, Matrix, Mattermost or iMessage to a pane: send instructions from the chat, and the answer comes back to the same conversation when the turn ends.',
          'ja-JP': 'Telegram、Discord、Slack、Feishu/Lark、DingTalk、Matrix、Mattermost、iMessage をペインにつなぎ、チャットから指示を送ると、ターン終了時に同じ会話へ結果が返ります。',
        },
        where: {
          'zh-TW': '設定 → Channels，再按分格標題列的聊天按鈕',
          'en-US': 'Settings → Channels, then the chat button in a pane header',
          'ja-JP': '設定 → チャンネル、次にペインヘッダーのチャットボタン',
        },
      },
      {
        icon: '🎙',
        name: { 'zh-TW': '語音輸入', 'en-US': 'Voice Input', 'ja-JP': '音声入力' },
        tagline: {
          'zh-TW': '按住快捷鍵說話，放開後文字就打進目前的分格。辨識完全在本機進行，語音不會離開這台電腦。',
          'en-US': 'Hold a key and speak; let go and the words are typed into the focused pane. Transcription runs entirely on this machine — your voice never leaves it.',
          'ja-JP': 'キーを押しながら話し、離すとフォーカス中のペインに文字が入力されます。文字起こしはすべてこのマシン上で行われ、音声は外に出ません。',
        },
        where: {
          'zh-TW': '設定 → 語音輸入（預設關閉）',
          'en-US': 'Settings → Voice Input (off by default)',
          'ja-JP': '設定 → 音声入力（初期状態はオフ）',
        },
      },
    ],
    highlights: [
      {
        'zh-TW': 'Channels：平台在「設定 → Channels」設定一次，之後每個分格都能從標題列的聊天按鈕綁到一個聊天位置（Telegram 論壇主題、Discord/Slack 討論串…）。只有配對過的傳送者能下指令；CLI 要求權限時，會把選項送到聊天室讓你回答，但永遠不會代按「永久允許」。',
        'en-US': 'Channels: set a platform up once in Settings → Channels, then bind any pane to one chat location (a Telegram forum topic, a Discord or Slack thread, …) from the chat button in its header. Only paired senders can give instructions; when a CLI asks for permission the options are relayed to the chat for you to answer, and a permanent-allow option is never pressed from chat.',
        'ja-JP': 'チャンネル：プラットフォームは「設定 → チャンネル」で一度設定すれば、各ペインをヘッダーのチャットボタンから 1 つのチャット位置（Telegram フォーラムのトピック、Discord/Slack のスレッドなど）に結び付けられます。指示できるのはペアリング済みの送信者だけです。CLI が許可を求めると選択肢がチャットに届き、そこで回答できますが、「常に許可」がチャットから押されることはありません。',
      },
      {
        'zh-TW': '語音輸入：在「設定 → 語音輸入」打開並下載辨識模型後，按住快捷鍵（預設 Ctrl+Alt+M，也可以改成 fn 🌐、單獨的 ⌘ 或任一單鍵）說話。說話時就會即時顯示文字；只輸入、不送出，錄音中按 Enter 則結束並送出。中文預設轉成台灣繁體。',
        'en-US': 'Voice Input: turn it on in Settings → Voice Input and download the speech model, then hold the shortcut (Ctrl+Alt+M by default — or fn 🌐, a lone ⌘, or any single key) and speak. Words appear as you talk; they are typed, never sent — press Enter during a take to end it and send. Chinese comes out in Traditional (Taiwan) by default.',
        'ja-JP': '音声入力：「設定 → 音声入力」でオンにして音声モデルをダウンロードし、ショートカット（既定は Ctrl+Alt+M。fn 🌐、単独の ⌘、任意の単一キーにも変更可）を押しながら話します。話しながら文字が表示され、入力されるだけで送信はされません。録音中に Enter を押すと終了して送信します。',
      },
    ],
  },
  {
    version: '0.2.9',
    title: {
      'zh-TW': '排程工作、帳號命名、額度用完自動切帳號、日文介面',
      'en-US': 'Scheduled Work, Named Accounts, Quota Failover and a Japanese Interface',
      'ja-JP': 'スケジュール実行、アカウント名、クォータ切れ時の切り替え、日本語 UI',
    },
    highlights: [
      {
        'zh-TW': '「排程」分頁可以替 CLI 分格排工作：指定時間跑一次，或每 N 分鐘、每天、每週重複，時間到了就喚醒該分格並送出指令。',
        'en-US': 'Schedule work for a CLI pane from the Schedule tab: once at a set time, or every N minutes, daily or weekly — when due it wakes the pane and sends it the instruction.',
        'ja-JP': '「スケジュール」タブから CLI ペインの作業を予約できます。指定時刻に 1 回、または N 分ごと・毎日・毎週に繰り返し、時刻になるとペインを起こして指示を送ります。',
      },
      {
        'zh-TW': '每個 CLI 帳號都能命名，名稱會出現在分格標題列的額度徽章、帳號清單與切換通知。',
        'en-US': 'Name every CLI account; the name leads in the pane header’s quota badge, the account list and switch notices.',
        'ja-JP': 'CLI アカウントごとに名前を付けられ、ペインヘッダーのクォータバッジ、アカウント一覧、切り替え通知に表示されます。',
      },
      {
        'zh-TW': '帳號額度用完時，可以選擇關閉、只通知，或自動切到另一個帳號並接續對話。',
        'en-US': 'When an account runs out of quota, choose Off, Notify, or Auto — which switches to another account and resumes the conversation.',
        'ja-JP': 'アカウントのクォータが尽きたとき、オフ・通知のみ・自動（別のアカウントに切り替えて会話を再開）から選べます。',
      },
      {
        'zh-TW': '新增日文介面，可在「設定 → 語言」切換。',
        'en-US': 'A Japanese interface, chosen from Settings → Language.',
        'ja-JP': '日本語インターフェースを追加しました。「設定 → 言語」で切り替えられます。',
      },
    ],
  },
  {
    version: '0.2.8',
    title: {
      'zh-TW': '摺疊群組、整個專案一次回收、Claude 往上滑的先前提示回來了',
      'en-US': 'Fold a Group, Reclaim a Whole Project, and Claude\u2019s Scroll-Back Row Returns',
    },
    highlights: [
      {
        'zh-TW': '群組可以整個摺疊起來，側欄與專案標題都能操作。摺疊後拖曳那一列，被藏起來的子代會跟著走——以前只有父列會動，孩子留在原地。多選時只有你抓的那一列會展開成子樹，其他摺疊列仍單獨移動。',
        'en-US': 'A group folds up everything under it, from the sidebar or the workspace heading. Drag a folded row and the hidden descendants travel with it — before, the parent moved alone and left its children behind. In a multi-selection only the row you grabbed expands into its subtree.',
      },
      {
        'zh-TW': 'Claude Code 全螢幕時往上滑會顯示先前提示的那一列深色橫幅，之前會莫名消失。原因是 Navide 關分格時直接強制終止，claude 來不及跑自己的退出處理，在設定檔留下殘跡；累積兩次它就自己把全螢幕關掉。現在 macOS 與 Linux 會先送 SIGTERM 並等它收尾。**Windows 尚未支援**，追蹤於 #120。',
        'en-US': 'Claude Code\u2019s dim row of previous prompts — the one that appears when you scroll up in fullscreen — stopped showing for some people. Navide was terminating the pane outright, so claude never ran its own exit handler and left a trace behind; two of those and it turns fullscreen off itself. macOS and Linux now send SIGTERM and wait. **Not on Windows yet** — tracked in #120.',
      },
      {
        'zh-TW': '側欄可以一次回收整個專案的 CLI，每個分格變成點一下就能接續的佔位。正在使用的、等你回答的、有未送出文字的、還有無法接續的，都不會被收走。',
        'en-US': 'Reclaim a whole project\u2019s CLIs from the sidebar; each pane becomes a click-to-resume placeholder. The focused pane, one awaiting your answer, one holding unsent text and one that cannot be resumed are left alone.',
      },
      {
        'zh-TW': '在一個視窗裡開多個專案時，切換途中開的分格會被歸到「正要離開的那個專案」的群組底下，嚴重時還會把一個專案的群組記錄蓋掉另一個。這版修好了。**如果你在 0.2.7 已經遇到，舊資料要手動清**：關掉 Navide 後執行 scripts/repair-run-group-ids.py（預設乾跑、寫入前自動備份）。',
        'en-US': 'With two workspaces in one window, a pane opened mid-switch filed itself under the workspace being left, and saving could write one workspace\u2019s groups over another\u2019s. Fixed. **If 0.2.7 already mixed your rows**, the fix only stops new ones — close Navide and run scripts/repair-run-group-ids.py to clean up (dry-runs by default, backs up first).',
      },
      {
        'zh-TW': 'Navide Cloud 的分格清單改成依裝置 → 狀態 → 專案分層，可摺疊、可搜尋，不再是一長串。Welcome 的「New…」現在可以直接命名新資料夾，不必再靠系統對話框改名。',
        'en-US': 'The Navide Cloud pane list nests by device, state and workspace, foldable and searchable, instead of one flat run of rows. Welcome\u2019s New… now asks for a name rather than leaving you to rename in the file picker.',
      },
    ],
  },
  {
    version: '0.2.7',
    title: {
      'zh-TW': 'Codex 分格不再誤判失敗、更新改走自家載點',
      'en-US': 'Codex Panes Stop Failing, Updates Come From Our Own Mirror',
    },
    highlights: [
      {
        'zh-TW': 'Codex 分格開起來約 30 秒後被判「失敗」、但 Codex 自己明明還停在提示字元——這個已修。原因是建立終端機時要先掃完該廠商的整棵 session 樹（Codex 會逐一打開每個 rollout 檔讀檔頭），樹一大就超過前端 30 秒的等待上限。現在 PTY 一起來就先回報成功，掃描在背後跑。',
        'en-US': 'A Codex pane that reported failed about 30 seconds after starting — while Codex itself sat at its prompt — is fixed. Creating a terminal waited for a scan that opens every rollout file in the vendor\u2019s session tree; on a large tree it ran past the renderer\u2019s 30-second deadline. The pane now reports success as soon as its PTY is up, and the scan runs behind it.',
      },
      {
        'zh-TW': 'Codex CLI 0.155 改了日誌格式，分格命名因此空白、每呼叫一次工具就誤報回合結束——已跟上新格式，命名恢復，回合以 task_complete 為準。',
        'en-US': 'Codex CLI 0.155 changed its rollout log, leaving pane names blank and reporting a turn finished on every tool call. The reader now follows the new format: names come back, and a turn ends at task_complete.',
      },
      {
        'zh-TW': 'App 內自動更新改成優先向 dl.navide.dev 取得，和官網下載按鈕同一個載點，連不上時才退回 GitHub。GitHub 的檔案主機在部分網路下只有數十 KB/s，200 MB 的安裝檔常常下不完。',
        'en-US': 'In-app updates now come from dl.navide.dev first — the same host the website\u2019s download buttons use — and fall back to GitHub only when the mirror cannot be reached. GitHub\u2019s asset host runs at tens of KB/s on some networks, too slow to finish a 200 MB installer.',
      },
      {
        'zh-TW': '「設定」側欄的「外掛程式」群組併入「整合」：擴充功能與市集移到記憶體之後；「通知」從冗長的一般頁獨立成自己的分頁，排在版面之後。搜尋設定仍然找得到每一列。',
        'en-US': 'The Settings sidebar folds its Plugins group into Integrations — Extensions and Marketplace now sit after Memory — and Notifications leaves the long General page for a tab of its own after Layout. Searching Settings still finds every row.',
      },
      {
        'zh-TW': '從專案標題的 ＋ 選單點另一個 CLI，現在只是「開這一次」，不會把它改成預設。要換預設請用 Ctrl+1～9 或設定。',
        'en-US': 'Picking another CLI from a workspace heading\u2019s ＋ menu now opens it once instead of changing the default. Ctrl+1\u20269 and Settings still set the default.',
      },
    ],
  },
  {
    version: '0.2.6',
    title: {
      'zh-TW': 'Marketplace 獨立分頁、原生選單跟隨語言、用量徽章不再誤亮',
      'en-US': 'Marketplace Page, Localized Native Menu, Usage Badge That Stays Honest',
    },
    highlights: [
      {
        'zh-TW': '「設定 → 外掛程式」現在是兩頁：搜尋與安裝擴充功能請到新的「市集」；「擴充功能」頁只剩已安裝清單，而原本獨立的「執行政策」分頁變成這一頁最上方的區塊，沒有消失。「Navide Cloud」也從「一般」群組搬到「帳號與代理」。',
        'en-US': 'Settings → Extensions is now two pages: search and install on the new Marketplace page; Extensions keeps what is installed, with the former Execution Policy tab folded into a block at its top. Navide Cloud moves from General to Accounts & Agents.',
      },
      {
        'zh-TW': 'Electron 原生選單（檔案／編輯／檢視／視窗）跟隨介面語言，切換語言時即時重建。專案標題的 ⋯ 選單收進了原本只有右鍵才有的動作（在 Finder 開啟、複製路徑、重新命名、獨立視窗、關閉工作區）。',
        'en-US': 'The native application menu follows the UI language and rebuilds when you switch. A workspace\u2019s ⋯ menu gains the actions that used to need a right-click: reveal in Finder, copy path, rename, open in its own window, close.',
      },
      {
        'zh-TW': '用量上限徽章改以帳號的 /usage 讀數為準：終端裡出現的「已達上限」句子若與新讀數矛盾會被否決，不再因為重播歷史或討論額度而誤亮好幾個小時；反過來帳號真的用完時即使 CLI 沒印任何字也會亮。',
        'en-US': 'The usage-limit badge now trusts the account\u2019s /usage reading: a limit sentence in the terminal that contradicts a fresh reading is overruled, so a replayed transcript or a conversation about quotas no longer lights it for hours; and it lights from the reading alone when the account really is spent.',
      },
      {
        'zh-TW': '裝了 xAI grok 的機器不會再把它當成 Cursor CLI（同名的 agent 執行檔）；從「設定 → 帳號」登入現用 Claude／Kilo 帳號時分格不再秒退；Copilot 與 Muse 的登入按鈕現在直接執行各自的 login 指令。',
        'en-US': 'grok is no longer detected or launched as Cursor CLI (same `agent` binary name); signing in to the current Claude or Kilo account from Settings → Accounts no longer kills the pane; Copilot and Muse sign in with their own login commands.',
      },
      {
        'zh-TW': 'Codex 若每次開分格都跳「Hooks need review」，看過一次後這台機器就不再注入該 hook——session 綁定改走 log 偵測，功能不缺但目前沒有 UI 可以重新開啟。',
        'en-US': 'If Codex asks "Hooks need review" on every pane, seeing it once now stops the hook being injected on this machine; session binding falls back to log detection, and there is no UI yet to turn it back on.',
      },
      {
        'zh-TW': '說明中心新增「Windows、Linux 與跨裝置」主題與「用量」章節，介面標籤改由產品自身的翻譯鍵引用，修正了二十處寫錯的說明。側欄拖曳已折疊的父列會連同隱藏的子樹一起搬。',
        'en-US': 'Help gains a Windows, Linux & cross-device topic and a Usage section; interface labels in help text now come from the same keys the UI renders, correcting twenty descriptions. Dragging a folded pane row carries its hidden subtree along.',
      },
    ],
  },
  {
    version: '0.2.5',
    title: {
      'zh-TW': '每個 CLI 的啟動設定、一次關掉整組面板',
      'en-US': 'Per-CLI Launch Settings, Closing a Whole Branch at Once',
    },
    highlights: [
      {
        'zh-TW': '「設定 → CLI Agents」現在把每個 CLI 的東西收在同一頁：預設模型與 reasoning effort、自訂啟動指令、額外環境變數、權限略過、推送通道、安裝引導。手動開分格的對話框也多了 Model 與 Effort 欄位。注意：填了自訂啟動指令就等於完全接管命令列，Navide 不會再往上加任何參數（包含預設模型與權限略過）。',
        'en-US': 'Settings → CLI Agents now holds everything about a CLI in one place: a default model and reasoning effort, a custom launch command, extra environment variables, permission bypass, push channels and guided install. The manual spawn dialog gains Model and Effort fields. Note: a custom launch command takes the command line over completely — Navide adds nothing to it, including the default model and the permission-bypass flag.',
      },
      {
        'zh-TW': '分格右鍵選單新增「一次關掉這個與它衍生的全部代理」，不必再看著子代理重新掛到別的父節點上。',
        'en-US': 'A pane\u2019s context menu can now close it together with every agent it spawned, instead of leaving the children to reattach to another parent.',
      },
      {
        'zh-TW': '額度用盡的 ⛔ 徽章可以點掉了（會先確認），正在等額度的 loop 會立刻續跑；也修好了「關掉一次之後，隔天或切回該帳號再次撞到額度卻完全沒有提示」的問題。',
        'en-US': 'The out-of-quota badge can be dismissed (with a confirmation), and a loop waiting on quota resumes at once. It also no longer swallows the next real limit the following day, or when you switch back to the account that ran out.',
      },
      {
        'zh-TW': '修好用 npm -g／nvm／volta／pnpm／bun 安裝的 CLI 從 Finder 啟動時開不了分格（「在終端機跑得動、在 Navide 開不起來」），安裝引導也改成 shell 真的回報找不到指令才提示。',
        'en-US': 'Fixed panes refusing to open for a CLI installed through npm -g, nvm, volta, pnpm or bun when Navide was started from Finder — the "works in Terminal, will not open in Navide" case. Guided install now waits until the shell actually reports the command is missing.',
      },
      {
        'zh-TW': 'macOS 上 nvm 的路徑順序改了：你用 nvm use 選的 node 版本不會再被換掉。若你原本（無意間）依賴 Navide 把 nvm 的 node 排到最前面，現在拿到的會是你自己 shell PATH 裡的那一個。',
        'en-US': 'On macOS the nvm directories now come after your own PATH, so the node you selected with nvm use is no longer replaced. If you were relying on Navide putting an nvm node first, you will now get the one your shell would.',
      },
      {
        'zh-TW': 'Pipeline 的「繼續執行」修好了——原本每個開出來的分格都會以「cwd does not exist」失敗；連點兩次也不會再重複開。',
        'en-US': 'Resuming a pipeline stage works again — every pane it opened used to fail with "cwd does not exist" — and pressing Resume twice no longer spawns the stage twice.',
      },
    ],
  },
  {
    version: '0.2.4',
    title: {
      'zh-TW': 'Token Monitor 與額度週期、下載鏡像',
      'en-US': 'Token Monitor & Quota Cycles, Download Mirror',
    },
    highlights: [
      {
        'zh-TW': '新增「視窗 → Token Monitor」獨立視窗：每輪 token 用量與模型分佈、5 小時／月／年額度週期彙總，以及 14／30／90 天的平均與中位數。額度觀測只讀既有輪詢資料，不會多送任何請求。',
        'en-US': 'New Window → Token Monitor: per-turn token usage and model mix, 5-hour / monthly / yearly quota cycles, and 14/30/90-day averages and medians. Quota observations reuse existing polls and send no extra provider requests.',
      },
      {
        'zh-TW': '更正：原本預告的「設定 → Sharing」分頁在 0.2.4 出貨前已移除、等待重新設計。匯出／匯入設定全集仍可在「設定 → General → 設定管理」使用；雲端分享碼與已配對裝置清單尚未推出。',
        'en-US': 'Correction: the Settings → Sharing page announced for this release was removed before 0.2.4 shipped and is awaiting a redesign. Exporting and importing the settings bundle is still available under Settings → General → Settings Management; the cloud share code and paired-device list did not ship.',
      },
      {
        'zh-TW': '關閉工作區時可選擇保留 CLI 繼續在背景執行：右鍵選單分成「關閉工作區」與「關閉工作區與其中的分格」，關掉畫面不再等於砍掉正在跑的 agent。',
        'en-US': 'Closing a workspace can now leave its CLI panes running: the context menu separates "close workspace" from "close workspace and its CLI panes", so putting a project away no longer kills the agents working in it.',
      },
      {
        'zh-TW': '下載改走鏡像 dl.navide.dev：GitHub 載點連不上或太慢時，官網會自動改用鏡像，App 內更新也會在 GitHub 失敗後改走鏡像重試一次。',
        'en-US': 'Downloads now have a mirror at dl.navide.dev: the website switches to it automatically when GitHub is unreachable or slow, and the in-app updater retries there after a network failure on GitHub.',
      },
      {
        'zh-TW': '終端機輸入在 CLI 大量輸出時不再卡住；工作區側邊欄支援子樹摺疊；Codex 分格重啟後能正確接回原本的對話。',
        'en-US': 'Terminal input no longer stalls while a CLI floods the pane with output; the workspace sidebar folds subtrees; and Codex panes reconnect to their original conversation after a restart.',
      },
    ],
  },
  {
    version: '0.2.3',
    title: {
      'zh-TW': '四平台同一版本、Windows ARM64 原生版',
      'en-US': 'One Build for Four Platforms, Native Windows ARM64',
    },
    highlights: [
      {
        'zh-TW': 'macOS、Windows x64、Windows ARM64 與 Linux x64 首次由同一個 commit 出貨；Windows on Arm 有了原生安裝檔，不再靠模擬執行。',
        'en-US': 'macOS, Windows x64, Windows ARM64 and Linux x64 ship from one commit for the first time, and Windows on Arm gets a native installer instead of running emulated.',
      },
      {
        'zh-TW': '修正終端機分格在分析器輪詢期間逾時的問題（外連 TLS 內容改為只建一次且不佔用事件迴圈）。',
        'en-US': 'Fixed terminal panes timing out while the analyzer polled: the outbound TLS context is now built once, off the event loop.',
      },
      {
        'zh-TW': 'MCP 分格可接續既有的 CLI 對話；側邊欄拖放會建立分格血緣關係。',
        'en-US': 'MCP panes can resume an existing CLI conversation, and sidebar drag-and-drop assigns pane lineage.',
      },
    ],
  },
  {
    version: '0.2.2',
    title: {
      'zh-TW': 'Windows 與 Linux 跨平台支援、Prompt Skills 自訂圖示與工作區別名',
      'en-US': 'Windows & Linux Multi-Platform Support, Custom Prompt Skill Icons & Workspace Aliases',
    },
    highlights: [
      {
        'zh-TW': 'Windows 與 Linux 正式支援：新增 Windows NSIS 安裝包、ConPTY 終端機與 DPAPI 安全加密；Linux 支援 AppImage（內建靜態 FUSE3 執行期）與桌面整合。',
        'en-US': 'Windows & Linux support: Official Windows NSIS installer, ConPTY terminal, and DPAPI encryption; Linux AppImage with static FUSE3 runtime and desktop integration.',
      },
      {
        'zh-TW': 'Prompt Skills 升級：支援自訂 Emoji/單字元圖示與 24 款內建向量圖示；非預設技能支援一鍵單次呼叫（One-shot Cast），不再強制循環。',
        'en-US': 'Prompt Skills enhancements: Support for custom single-character emoji icons and 24 builtin vector icons, plus one-shot casting for non-default skills without loop lock.',
      },
      {
        'zh-TW': '工作區別名與階層狀態：支援設定工作區顯示名稱別名；側邊欄整合子 Agent 樹狀狀態標籤（Subtree Status）、Token 消耗分組與長路徑清晰展示。',
        'en-US': 'Workspace aliases & hierarchy status: Custom workspace display names, sidebar subtree status badges, token attribution by run group, and clear path hierarchy.',
      },
      {
        'zh-TW': 'Plans 穩定性加固：實作單一飛行（Single-flight）併發掃描合併與防抖機制，支援目錄搬移即時追蹤與重試復原。',
        'en-US': 'Plans performance & hardening: Single-flight concurrent scan coalescing, debounced watcher events, directory move tracking, and recovery retries.',
      },
      {
        'zh-TW': 'MCP 與訊息協議加強：支援喚醒冷啟動分格、Ack-only 確認訊息不佔用終端輸入、以及多裝置連線感知。',
        'en-US': 'MCP & messaging extensions: Wake cold-restored agent panes, ack-only receipt messages, and multi-device presence hints.',
      },
    ],
  },
  {
    version: '0.2.1',
    title: {
      'zh-TW': '外掛架構升級：打包 Plans 執行期與執行策略（Execution Policy）設定',
      'en-US': 'Plugin Runtime Upgrade: Packaged Plans & Execution Policy',
    },
    highlights: [
      {
        'zh-TW': 'Plans 外掛化：計畫文件遷移至獨立打包的 navide.plans 外掛執行期，支援離線執行、沙盒隔離與容錯復原。',
        'en-US': 'Packaged Plans runtime: Plans migrated to the isolated navide.plans plugin runtime with fallback recovery.',
      },
      {
        'zh-TW': '執行策略（Execution Policy）加固：新增設定介面與黑白名單防護，加強 Agent 執行命令與檔案系統權限控制。',
        'en-US': 'Execution Policy hardening: New settings pane with allowlist/denylist modes to tightly govern agent authority.',
      },
      {
        'zh-TW': '外部 MCP 控制協議擴充：支援 Pipeline 啟動與重啟、階段與角色定義、工作區與用量資源讀取。',
        'en-US': 'Expanded MCP control: Pipeline management, stage/role definitions, and workspace/usage resources.',
      },
      {
        'zh-TW': '外掛後端健康監控優化：提高冷啟動逾時時間，避免重載環境下誤入復原模式。',
        'en-US': 'Plugin backend supervisor: Longer cold boot timeout budget to prevent spurious recovery fallback.',
      },
    ],
  },
  {
    version: '0.2.0',
    major: true,
    title: {
      'zh-TW': 'Navide Cloud 上線：你的裝置，連成一個 agent 網路',
      'en-US': 'Navide Cloud is here: your devices, joined into one agent network',
    },
    spotlight: {
      name: 'Navide Cloud',
      tagline: {
        'zh-TW': '一個帳號，把你所有裝置上的 agent 串成一個私有網路。',
        'en-US': 'One account joins the agents on every device you own into one private network.',
      },
      points: [
        {
          'zh-TW':
            '看得到你的裝置：登入同一個帳號，就能看到哪些機器在線、各自開了哪些 agent、在忙什麼。',
          'en-US':
            'See your machines: sign in on each one and you can tell which are online, which agents they are running, and what those agents are doing.',
        },
        {
          'zh-TW':
            '跨裝置派工：這台的 agent 可以直接對另一台的 agent 下指令、等它回話，就像它們在同一台機器上。',
          'en-US':
            'Hand work across devices: an agent here can instruct an agent there and wait for its answer, as if they shared a machine.',
        },
        {
          'zh-TW':
            '六位數確認才算數：配對時兩台機器各自算出同一組六位數，兩邊都按「一致」才建立信任——中間人做不出這組數字。',
          'en-US':
            'Six digits, confirmed at both ends: pairing shows the same six digits on both machines and trusts neither until both people say they match — a relay cannot produce them.',
        },
        {
          'zh-TW':
            '電腦之間的訊息內容會先加密才離開本機。還沒拿到對方的加密金鑰時（例如對方是舊版本）不會加密，伺服器讀得到。Navide 不會上傳你裝置的私鑰。',
          'en-US':
            'The content of messages between computers is encrypted before it leaves your machine. When your computer does not yet have the other computer\'s encryption key (for example, when the other computer runs an older version), it is not encrypted and the server can read it. Navide does not upload your device\'s private key.',
        },
        {
          'zh-TW':
            '預設誰都不准：外來訊息一律拒收，除非你寫下規則放行；封鎖優先於一切規則，連你自己的裝置也擋。',
          'en-US':
            'Nothing is allowed by default: messages from other devices are refused until a rule of yours allows them, and a block outranks every rule — including one for your own machines.',
        },
      ],
    },
    highlights: [
      {
        'zh-TW':
          'MCP 新增四個工具：cli_interrupt（中止對方正在跑的回合）、cli_whoami（問自己是誰）、cli_read_incoming（讀收件匣）、cli_cancel_message（收回還沒送達的訊息）。cli_open_agent 現在也能指定模型與推理強度。',
        'en-US':
          'Four new MCP tools: cli_interrupt (stop a turn in progress), cli_whoami, cli_read_incoming, and cli_cancel_message (take back a message that has not landed). cli_open_agent can now pick the model and reasoning effort.',
      },
      {
        'zh-TW':
          '側欄血緣導軌：分格依「誰開出誰」畫出連續的分支軌，滑過會整條亮起；執行群組列改為黏頂區段標題，附自己的 ＋ 按鈕。',
        'en-US':
          'Sidebar lineage rails: panes are drawn on continuous branch rails showing which opened which, with the whole trunk highlighting on hover. Run-group rows became sticky section headers with their own ＋.',
      },
      {
        'zh-TW':
          '關閉分格前先提醒：還在跑的回合、排隊中的訊息、以及會一起消失的子分格，會在你按下關閉前列出來。',
        'en-US':
          'Advice before you close a pane: an active turn, queued messages, and child panes that would go with it are listed before the pane closes.',
      },
      {
        'zh-TW':
          '終端機拿回控制終端：PTY 子行程現在有自己的 controlling terminal，sudo 密碼提示、Ctrl+C 與視窗縮放通知都恢復正常。',
        'en-US':
          'Panes get a controlling terminal: PTY children now own one, which restores sudo password prompts, Ctrl+C, and resize notifications.',
      },
      {
        'zh-TW':
          '狀態徽章可自訂：Settings 新增徽章分頁，色盤與文字都能改；分頁狀態圓點改為方形，與側欄群組記號一致。',
        'en-US':
          'Customizable status badges: a new settings pane for badge palettes and labels, and the tab status dot is now square to match the sidebar group key.',
      },
      {
        'zh-TW':
          '關閉 App 有畫面了：退出流程會顯示進度覆蓋層，讓你看到它正在收尾而不是卡住。',
        'en-US':
          'Quitting shows its work: a shutdown overlay reports the teardown sequence instead of leaving the window looking frozen.',
      },
      {
        'zh-TW':
          '本機攻擊面收斂：CLI hook 端點、HTTP 檔案路由與 MCP 伺服器清單全部改為需要驗證，並封掉兩條路徑穿越與非 loopback 的 Host 標頭。',
        'en-US':
          'A smaller local attack surface: CLI hook endpoints, HTTP file routes and the MCP server list all require authentication now, and two path-traversal bypasses plus non-loopback Host headers are refused.',
      },
      {
        'zh-TW':
          '啟動與重繪更省：活動掃描只看有分格在跑的工作區、分格檢視不再重複重繪、WebGL 游標閃爍計時器不再洩漏，較重的對話框改為閒置時預先載入。',
        'en-US':
          'Lighter startup and redraw: activity scanning is scoped to workspaces with live panes, unchanged pane views skip re-render, the WebGL cursor-blink timer no longer leaks, and heavy modals prewarm while idle.',
      },
      {
        'zh-TW':
          '計畫文件可封存：新增 plan_archive 工具、封存區段與批次封存，完成的計畫不再擠在清單裡。',
        'en-US':
          'Plans can be archived: a plan_archive tool, an archived section, and batch archiving keep finished plans out of the list.',
      },
    ],
    note: {
      'zh-TW':
        '要開始使用 Navide Cloud：點標題列右上角的雲朵圖示登入，在另一台裝置登入同一個帳號，然後在兩邊按「配對」並核對那六位數。沒有登入的話，這一版的其他功能完全不受影響。',
      'en-US':
        'To start using Navide Cloud: click the cloud mark in the titlebar and sign in, sign in to the same account on another device, then press Pair on both and check the six digits match. Everything else in this release works exactly the same if you never sign in.',
    },
  },
  {
    version: '0.1.93',
    title: {
      'zh-TW': 'Git 插件 Manifest v2 遷移、MCP 核心模組化、插件主題即時同步與 UI 控制增強',
      'en-US': 'Git Plugin Manifest v2 Runtime, Modular MCP Core, Plugin Theme Sync & UI Control',
    },
    highlights: [
      {
        'zh-TW':
          'Git 插件 Manifest v2 架構遷移：全面切換至 Manifest v2 插件沙盒運行時，支援持久化儲存分區與獨立 Host/Plugin 傳輸適配層。',
        'en-US':
          'Git Plugin Manifest v2 Migration: fully cut over to Manifest v2 isolated sandbox runtime with durable storage partitioning and decoupled transport adapters.',
      },
      {
        'zh-TW':
          'MCP 核心伺服器模組化解耦：將 MCP 伺服器核心抽離至獨立模組，計畫（Plan）工具改由插件透過標準擴充點註冊。',
        'en-US':
          'Modular MCP Server Architecture: decoupled the core MCP server into dedicated modules with plan tools registered cleanly via plugin extension points.',
      },
      {
        'zh-TW':
          '插件 WebView 即時主題同步：主進程在 Guest WebView 附加時自動同步 Host 主題與外觀變更，徹底解耦 Preload 全局橋接。',
        'en-US':
          'Plugin WebView Theme Synchronization: main process automatically syncs host theme states and switch events to guest webviews upon attachment.',
      },
      {
        'zh-TW':
          '外部 MCP UI 快照與目標工作區過濾：ui_snapshot 與 ui_diagnostics 工具支援精準指定目標工作區路徑，強化多視窗自動化控制。',
        'en-US':
          'Target Workspace Filtering for UI MCP: ui_snapshot and ui_diagnostics tools now support targeting specific workspace paths across multi-window setups.',
      },
      {
        'zh-TW':
          '側邊欄工作區拖曳與層級縮排優化：完善多工作區拖曳分離為獨立視窗的手勢反饋，並修復子分格折疊導軌與縮排對齊。',
        'en-US':
          'Sidebar Workspace Drag-Out & Lineage Rails: enhanced gestures for dragging workspaces into standalone windows and resolved lineage rail indentation alignment.',
      },
      {
        'zh-TW':
          'Git 左側面板佈局與剪貼簿路徑安全修復：修復左側面板 Flex 容器排版防止區塊裁切，並淨化拖放檔案名稱避免輸入重試遺失。',
        'en-US':
          'Git Panel Flex Layout & Drag-Drop Path Sanitization: fixed column flex layout preventing clipped panel sections and sanitized dropped file paths.',
      },
    ],
  },
  {
    version: '0.1.92',
    title: {
      'zh-TW': '終端 @ 提及選單、原生 MCP/Memory 管理、Prompt Skills 與縮放重排優化',
      'en-US': 'Terminal @-Mention Menu, Native MCP & Memory Panes, Prompt Skills & Resize Reflow Fixes',
    },
    highlights: [
      {
        'zh-TW':
          '終端 @ 提及選單與冷還原修復：在終端輸入 @ 即時彈出跨分格與上下文候選選單，並修復冷還原分格註冊 handle 與深淺主題固定色盤適配。',
        'en-US':
          'Terminal @-Mention Menu & Lazy Restore Fix: popup mention menu for panes and context autocomplete on @, with lazy restore handle registration and terminal palette styling.',
      },
      {
        'zh-TW':
          '原生 MCP 伺服器與 Native Memory 管理分格：獨立視覺化分格支援 MCP 伺服器健康檢查、工具調用診斷與系統進程記憶體即時採樣分析。',
        'en-US':
          'Native MCP & Memory Management: dedicated visual panes for MCP server health diagnostics, tool inspection, and kernel-level memory monitoring.',
      },
      {
        'zh-TW':
          'Prompt Skills 懸浮技能選取器：終端頂部新增技能快捷輪播選單，支援懸浮預覽與一鍵施放常用 Prompt 技能。',
        'en-US':
          'Prompt Skills Hover Picker: quick carousel menu for invoking and previewing reusable prompt skills directly from the terminal.',
      },
      {
        'zh-TW':
          '終端寬度縮放雙層競態修復：引入 Ack Barrier 與 Generation Guard，徹底消除視窗縮放與 TUI 寬度重排時的畫面殘留問題。',
        'en-US':
          'Terminal Resize Reflow Dual-Race Fix: incorporates ack barrier and generation guard to prevent resize race conditions and frame residue.',
      },
      {
        'zh-TW':
          'Droid (Factory) CLI 正式整合：新增 Droid 官方支援，支援參數自訂、日誌串流與獨立進程生命週期管理。',
        'en-US':
          'Droid (Factory) CLI Vendor: official Droid integration with tailored settings, log streaming, and lifecycle management.',
      },
      {
        'zh-TW':
          'Preview 預覽面板日誌與 MCP 遠端讀取：環形緩衝區自動捕獲 Console 與 Network 請求，並提供 MCP 診斷工具。',
        'en-US':
          'Preview Console/Network Ingestion & MCP Tools: ring-buffer log capture for preview panels with remote MCP inspection tools.',
      },
    ],
  },
  {
    version: '0.1.91',
    title: {
      'zh-TW': '全新資源管理器、背景子代理追蹤、Loop 迴圈等待退避與日誌防護',
      'en-US': 'Resource Manager, Background Subagent Tracking, Loop Wait Backoff & Log Stability',
    },
    highlights: [
      {
        'zh-TW':
          '全新資源管理器 (Resource Manager)：整合 CPU 佔用、記憶體與 Token 消耗即時監控，支援全局分格跳轉與閒置回收。',
        'en-US':
          'Unified Resource Manager: real-time CPU, memory, and token monitoring with cross-window pane jumping and idle reclaim.',
      },
      {
        'zh-TW':
          '背景子代理追蹤與 Loop 等待退避：支援 <<LOOP_WAIT>> 標記與階梯式退避，精準識別子代理執行狀態，防止迴圈空轉。',
        'en-US':
          'Subagent Tracking & Loop Wait Backoff: supports <<LOOP_WAIT>> markers and tiered backoff to prevent loops from spinning on background tasks.',
      },
      {
        'zh-TW':
          '工作區多視窗拖曳交接：側邊欄工作區標題支援拖曳至獨立新視窗，無縫移交運作中的 Agent 會話。',
        'en-US':
          'Workspace Detach Gesture: drag workspace headers out to their own windows without interrupting active agent processes.',
      },
      {
        'zh-TW':
          '日誌讀取與回合結束訊號防護：修復未完成行導致 High-Water Mark 提前推進的問題，確保回合結束訊號不遺失。',
        'en-US':
          'Log Ingestion & Turn-End Protection: prevents half-written log lines from prematurely advancing watermarks and dropping turn ends.',
      },
      {
        'zh-TW':
          'Claude 配額直接查詢：改採 Print 模式直接非同步執行獲取額度與原因，消除終端模擬輸入的延遲與誤報。',
        'en-US':
          'Claude Quota Direct Probing: fetches Claude quotas directly via print mode, eliminating PTY input lag and false errors.',
      },
    ],
  },
  {
    version: '0.1.90',
    title: {
      'zh-TW': '終端 PTY 二進位幀串流傳輸與後端日誌探索效能優化',
      'en-US': 'Terminal PTY Binary Frame Streaming & Background Rescan Performance',
    },
    highlights: [
      {
        'zh-TW':
          '終端 PTY 二進位幀傳輸：終端輸出全面改採 WebSocket Binary Frame 串流，避免 JSON 字串編碼與轉義負擔，巨量輸出更加極速流暢。',
        'en-US':
          'PTY Binary Frame Streaming: terminal outputs now stream over WebSocket binary frames, eliminating JSON escaping overhead for high-speed terminal throughput.',
      },
      {
        'zh-TW':
          '後端檔案探索非同步化：日誌監控（LogWatcher）磁碟檔案探索全面移至背景執行緒，徹底杜絕大型專案下的主事件循環延遲。',
        'en-US':
          'Non-blocking Rescan Discovery: moves disk session discovery into background threads, keeping the main asyncio event loop completely responsive.',
      },
    ],
  },
  {
    version: '0.1.89',
    title: {
      'zh-TW': '官方 Brand 視覺升級、Git 多倉庫選擇器、靜音閒置回收與品質守衛',
      'en-US': 'Official Brand Assets, Git Multi-Repo Selector, Quiet Idle Sweep & Quality Gates',
    },
    highlights: [
      {
        'zh-TW':
          '官方 Brand Assets 視覺升級：全新深淺色 Logo、向量 SVG、macOS Canvas 規範應用程式圖標與多尺寸 Web Favicon。',
        'en-US':
          'Official Brand Assets: new light/dark logos, vector SVGs, macOS canvas icons, and multi-size web favicons.',
      },
      {
        'zh-TW':
          'Git 多倉庫選擇器：工作區包含多個 Git 倉庫時，Git 面板支援下拉快速切換當前焦點儲存庫。',
        'en-US':
          'Git Multi-Repo Selector: easily switch between repositories in multi-repository workspaces directly within the Git pane.',
      },
      {
        'zh-TW':
          '定時閒置回收靜音：背景定時掃描並回收長時間閒置的 CLI 終端時僅記錄於日誌，不再彈出打擾 Toast 提示。',
        'en-US':
          'Quiet Idle Sweep: background timed idle sweeps log quietly without popping up disruptive toast notifications.',
      },
      {
        'zh-TW':
          'WebSocket 指數退避重連：WebSocket 連線中斷時自動依指數退避策略重試連線（1.5s 至 30s）。',
        'en-US':
          'WebSocket Exponential Reconnect: automatic reconnection with exponential backoff on dropped WebSocket connections.',
      },
      {
        'zh-TW':
          'Ruff 靜態分析與發布守衛：發布流程正式引入 Ruff ASYNC 與 F821 規則檢查，嚴防未定義變數與 Event Loop 阻塞。',
        'en-US':
          'Release Quality Gates: integrates Ruff ASYNC and F821 checks into release gates to guard against unhandled imports and loop stalls.',
      },
    ],
  },
  {
    version: '0.1.88',
    title: {
      'zh-TW': '後端 Event Loop 延遲監控、視窗最小尺寸防護與 Kimi 延遲優化',
      'en-US': 'Event-Loop Latency Watchdog, Window Minimum Dimensions & Kimi TUI Optimization',
    },
    highlights: [
      {
        'zh-TW':
          'Event Loop 延遲監控看門狗：每秒探測後端排程延遲，及時發現並記錄潛在的長耗時操作。',
        'en-US':
          'Event-Loop Latency Watchdog: monitors and logs backend scheduling latency to catch blocking operations early.',
      },
      {
        'zh-TW':
          '視窗最小尺寸限制：為桌面視窗設定合理的最小寬高防護，避免過度縮小導致介面擠壓。',
        'en-US':
          'Window Minimum Dimensions: enforces minimum window bounds to prevent layout distortion when resized small.',
      },
      {
        'zh-TW':
          'Kimi CLI 退出鍵瞬間響應：預設配置 escape sequence 延遲時間，消除 Kimi TUI 介面下的選單切換延遲。',
        'en-US':
          'Kimi TUI Esc Sequence Fix: configures escape timeouts so menu and navigation keys respond immediately.',
      },
      {
        'zh-TW':
          'Git 倉庫受限掃描時間：大型或網路檔案系統上的倉庫探索加入時間預算，不阻塞後端事件循環。',
        'en-US':
          'Bounded Git Discovery: bounds filesystem repository discovery scans with a timeout budget to keep the backend responsive.',
      },
    ],
  },
  {
    version: '0.1.87',
    title: {
      'zh-TW': '工作區 Slot 佈局、檔案預覽面板、Process 記憶體探針與閒置回收',
      'en-US': 'Workbench Layout Model, File Previews, Process Memory Probes & Idle Reclaim',
    },
    highlights: [
      {
        'zh-TW':
          '工作區 Slot 自訂佈局：支援左/右/底側欄自訂槽位與快捷鍵折疊切換。',
        'en-US':
          'Workbench Layout Model: custom slot containers across left, right, and bottom panels with collapse shortcuts.',
      },
      {
        'zh-TW':
          '檔案與產物預覽面板：支援 Markdown、HTML 與程式碼片段即時預覽，以及 Diff 唯讀檢視。',
        'en-US':
          'File & Artifact Previews: inline rendering for Markdown, HTML, code snippets, and Diff views.',
      },
      {
        'zh-TW':
          '後端 Process 記憶體探針：狀態列即時顯示後端與終端記憶體佔用與 Token 詳細統計。',
        'en-US':
          'Process Memory Telemetry: status bar popovers with real-time memory usage and token usage breakdowns.',
      },
      {
        'zh-TW':
          '終端長時間閒置回收：自動回收長時間無操作的 CLI 分格釋放系統記憶體，支援點擊一鍵恢復。',
        'en-US':
          'Terminal Idle Reclaim: automatically reclaims memory from long-idle CLI processes with one-click restore.',
      },
    ],
  },
  {
    version: '0.1.86',
    title: {
      'zh-TW': '階段分頁狀態燈號、⌘W 彈窗關閉優化、剪貼簿貼上防禦與 Dev 正式版隔離',
      'en-US': 'Stage Tab Status Dots, ⌘W Modal Close, Paste Timeout Defense & Dev/Prod Isolation',
    },
    highlights: [
      {
        'zh-TW':
          'StageTabBar 狀態燈號：頂部階段標籤新增彩色動態狀態燈號與 Tooltip，即時匯總該階段所有 Agent 的運行、提問等待或錯誤狀態。',
        'en-US':
          'Stage Tab Status Dots: stage tabs show live color status dots and tooltips summarizing running, awaiting question, or error states across all agents in that stage.',
      },
      {
        'zh-TW':
          '⌘W 彈窗關閉與防誤觸確認：按 ⌘W 優先關閉最上層 Modal 彈窗；關閉閒置 CLI 分格前新增防誤觸確認與「不再詢問」選項。',
        'en-US':
          '⌘W Modal Close & Pane Protection: ⌘W prioritizes closing open modals; closing idle panes includes a confirmation dialog with a "Don\'t ask again" option.',
      },
      {
        'zh-TW':
          '剪貼簿貼上防禦與逾時延長：延長 Paste ACK 逾時至 60 秒，避免 Agent 高負載輸出時誤報貼上遺失，精準區分逾時與真實傳輸中斷。',
        'en-US':
          'Paste Timeout Defense: extends paste ACK timeout to 60s to prevent false paste failure warnings during heavy terminal bursts.',
      },
      {
        'zh-TW':
          'Dev 與正式版全域隔離：Dev 模式主動保護正式版全域 Hooks 與日誌流，避免多實例搶佔端口與背景卡死。',
        'en-US':
          'Dev & Production Isolation: dev mode preserves production hooks and bounds startup scans so dev and production can run side-by-side without interference.',
      },
      {
        'zh-TW':
          'Manifest v2 外掛架構升級：支援 Combined 前後端外掛規範、發布者信任驗證、Shell Broker 與能力授權機制。',
        'en-US':
          'Manifest v2 Plugin Architecture: full support for combined frontend/backend plugins, publisher trust validation, and Shell Broker capability grants.',
      },
    ],
  },
  {
    version: '0.1.85',
    title: {
      'zh-TW': '外掛平台 Manifest v2 升級、發布者信任驗證與 Shell Broker 安全授權',
      'en-US': 'Manifest v2 Plugin Platform, Publisher Trust & Shell Broker Capability Grants',
    },
    highlights: [
      {
        'zh-TW':
          'Manifest v2 外掛架構：支援前後端組合（Combined）與後端專用外掛規範，外掛與主程式版本嚴格解耦。',
        'en-US':
          'Manifest v2 Plugin Platform: supports combined frontend/backend plugins and backend-only manifests decoupled from core versions.',
      },
      {
        'zh-TW':
          '發布者信任與能力授權：引進外掛發布者金鑰簽署與 Shell Broker 權限授權，確保外掛環境執行安全。',
        'en-US':
          'Publisher Trust & Capability Grants: introduces publisher signature checks and Shell Broker capability grants for hermetic plugin execution.',
      },
    ],
  },
  {
    version: '0.1.84',
    title: {
      'zh-TW': 'CLI 互傳訊息：投遞失敗回報、Claude Stop hook 直送、打字時暫緩投遞',
      'en-US': 'Inter-CLI Messaging: Delivery-Failure Notices, Claude Stop-Hook Hand-Over & Typing Hold',
    },
    highlights: [
      {
        'zh-TW':
          '投遞失敗回報：訊息送不到時，寄件分格會收到一則 `[Navide MSG] delivery failed` 系統通知，說明目標與原因。',
        'en-US':
          'Delivery-failure notices: when a message cannot be delivered, the sending pane receives a `[Navide MSG] delivery failed` notice naming the target and the reason.',
      },
      {
        'zh-TW':
          'Claude Stop hook 直送：Claude 分格回合結束時若有訊息在等，會直接經由 Stop hook 交給 agent 當下一步指令，完全不經過輸入框。',
        'en-US':
          'Claude Stop-hook hand-over: a message waiting for a Claude pane is handed to the agent as its next instruction when its turn ends, without ever touching the input box.',
      },
      {
        'zh-TW':
          '打字時暫緩投遞與整段貼上：目標分格有人在輸入時訊息會顯示為「輸入中」暫緩，注入一律以 bracketed paste 整段送入，不再打斷你打到一半的提示。',
        'en-US':
          'Typing hold & whole-paste injection: delivery waits while someone is typing in the target pane, and injections land as a single bracketed paste so a half-written prompt is never submitted with them.',
      },
      {
        'zh-TW':
          '訊息種類持久化與系統通知標章：訊息記錄面板會記住每則訊息的種類，系統通知重新載入後仍顯示「系統通知」標章。',
        'en-US':
          'Kind persistence & system-notice badge: the message log remembers each message\'s kind, so system notices keep their "system notice" badge across reloads.',
      },
    ],
  },
  {
    version: '0.1.83',
    title: {
      'zh-TW': '自訂快捷鍵編輯器、多面板批量拖曳與 CLI 提問狀態提示',
      'en-US': 'Custom Keybindings Editor, Multi-Pane Batch Dragging & QUESTION Status Badge',
    },
    highlights: [
      {
        'zh-TW':
          '自訂快捷鍵編輯器：重構全域快捷鍵系統並提供 Keybindings 編輯器，支援按鍵錄製、衝突偵測與一鍵恢復預設值。',
        'en-US':
          'Custom Keybindings Editor: overhauled keybinding engine with an interactive editor supporting live key recording, conflict detection, and default resets.',
      },
      {
        'zh-TW':
          '多分格批量拖曳與 Drop 貼上：支援 Shift 多選分格批量拖曳與 Ghost 懸浮圖示，可一次性拖入終端機貼上批量 @mention 標籤。',
        'en-US':
          'Multi-pane batch dragging & dropping: Shift-select multiple agent panes to drag with a ghost image and drop all @mention tags into terminals at once.',
      },
      {
        'zh-TW':
          'CLI 提問 QUESTION 標章與通訊優化：Agent 在終端等待提問回答時自動切換為橙色 QUESTION 標章，並優化 Agent 跨工作區通訊與訊息日誌持久化。',
        'en-US':
          'QUESTION badge & agent messaging: displays an orange QUESTION badge when an agent awaits input, with persistent agent message logging across workspaces.',
      },
    ],
  },
  {
    version: '0.1.82',
    title: {
      'zh-TW': 'Agents 側邊欄分頁獨立、未註冊帳號自動歸併與 Git Unstage 容錯優化',
      'en-US': 'Dedicated Agents sidebar tab, automatic account registration/deduplication & resilient Git unstage',
    },
    highlights: [
      {
        'zh-TW':
          'Agents 側邊欄分頁獨立：將代理人列表獨立為標籤分頁（⌘1 Agents、⌘2 Pipeline、⌘3 Explorer、⌘4 Git、⌘5 Plans），享有全高度獨佔捲動空間。',
        'en-US':
          'Dedicated Agents sidebar tab: split the agents list into its own tab (⌘1 Agents, ⌘2 Pipeline, ⌘3 Explorer, ⌘4 Git, ⌘5 Plans) with full-height scrollable space.',
      },
      {
        'zh-TW':
          '帳號自動註冊與重複去重：偵測到本機外部 CLI 登入自動建立 Profile 進行管理，並對同信箱多重登入自動去重歸併，保持選單簡潔。',
        'en-US':
          'Automatic account registration & deduplication: automatically creates profiles for new CLI logins and folds duplicate same-email credentials into single profiles.',
      },
      {
        'zh-TW':
          'Plan MCP 鑑權與 Git Unstage 容錯：Plan MCP 服務加入 Token 安全鑑權；Git 面板取消暫存（Unstage）自動過濾過期路徑並進行容錯重試。',
        'en-US':
          'Plan MCP auth & resilient Git unstage: added token security for Plan MCP server and auto-filtered stale pathspec retries on Git unstage actions.',
      },
    ],
  },
  {
    version: '0.1.81',
    title: {
      'zh-TW': '外部 CLI 憑證自動監控同步、Terminal 滾動無痕狀態與 Meta Muse Code Agent 支援',
      'en-US': 'Automatic credential sync watcher, smooth terminal scroll activity & Meta Muse Code CLI support',
    },
    highlights: [
      {
        'zh-TW':
          '外部 CLI 憑證自動監控同步：新增背景 Credential Watcher 服務，本機外部 CLI 登入或 Token 變更時自動同步寫入 Vault 快取與帳號切換面板。',
        'en-US':
          'Automatic credential sync watcher: added a background Credential Watcher service that syncs external CLI login changes into the profile vault and account switcher instantly.',
      },
      {
        'zh-TW':
          'Terminal 滾動活動時間繼承：優化終端機滾動狀態，長滾動期間活動時間戳記自動繼承，防止查看歷史紀錄時 RUNNING 狀態標籤誤閃為 IDLE。',
        'en-US':
          'Smooth terminal scroll activity: activity timestamps carry forward during sustained scrolling, preventing the RUNNING badge from flickering to IDLE while browsing history.',
      },
      {
        'zh-TW':
          'Meta Muse Code Agent 支援：新增對 Meta Muse Code CLI Agent 的選單支援、啟動與安裝檢測，並完備 CLI Vendor 開發手冊。',
        'en-US':
          'Meta Muse Code Agent support: added menu options, spawn detection, and installer checks for the Meta Muse Code CLI agent.',
      },
    ],
  },
  {
    version: '0.1.80',
    title: {
      'zh-TW': 'LLM 智慧分格命名、Copilot/Qwen Hooks 路由與 WebGL 終端加速',
      'en-US': 'LLM-assisted Pane Naming, Copilot/Qwen Hooks & WebGL Terminal Acceleration',
    },
    highlights: [
      {
        'zh-TW':
          'LLM 智慧標題命名與平滑升級：首回合對話完成後自動請求本地模型生成高適配性分格標題，並在不干擾使用者自訂命名的前提下平滑升級分格名稱。',
        'en-US':
          'LLM-assisted pane naming: automatically generates relevant pane titles using local models after the first turn and smoothly upgrades panel labels without overwriting custom renames.',
      },
      {
        'zh-TW':
          'Copilot / Qwen Hooks 路由與 Plan MCP 隔離：新增 Copilot 與 Qwen CLI 專屬 Hook 路由 Endpoint；Plan MCP Server 支援獨立目錄隔離與權限保護。',
        'en-US':
          'Copilot/Qwen CLI hooks & Plan MCP isolation: added dedicated hook endpoint routes for Copilot and Qwen CLI; isolated Plan MCP server homes with permission security.',
      },
      {
        'zh-TW':
          'WebGL 終端渲染加速與輸入緩衝：Terminal 支援 WebGL 硬體加速渲染，並新增 prepareGate 輸入緩衝防護，防止啟動準備階段丟失輸入按鍵。',
        'en-US':
          'WebGL terminal acceleration & input buffering: enabled WebGL hardware-accelerated rendering in Terminal with prepareGate input buffering during pane startup.',
      },
    ],
  },
  {
    version: '0.1.79',
    title: {
      'zh-TW': '剪貼簿圖片貼上轉檔、拖曳路徑轉義優化與 Agent 總覽詳情面板',
      'en-US': 'Clipboard image-to-file paste, escaped drop paths & Agent Overview panel',
    },
    highlights: [
      {
        'zh-TW':
          '剪貼簿截圖與拖曳路徑轉義：⌘V 貼上剪貼簿截圖自動寫入實體檔（`userData/dropped-files/`）；拖曳檔案自動使用斜線轉義格式，便於 CLI Agent 直接掃描識別。',
        'en-US':
          'Clipboard screenshot paste & escaped drop paths: ⌘V pasting a screenshot saves a real image file under `userData/dropped-files/`; dragged paths use backslash escaping for instant CLI agent scanning.',
      },
      {
        'zh-TW':
          'Agent 狀態總覽與狀態列面板互斥：新增 Agent 總覽面板 (`AgentOverviewPanel`) 與時間詳情面板 (`ClockPanel`)，狀態列 Popover 具備互斥開啟機制，且 UsageBadge 支援 Esc/Blur 自動關閉防護。',
        'en-US':
          'Agent Overview & status-bar popover management: added AgentOverviewPanel and ClockPanel, mutually exclusive status-bar popovers, and Esc/blur auto-dismissal for UsageBadge.',
      },
      {
        'zh-TW':
          '對話記錄保護與重連 Session 標題繼承：修復從 Claude/Grok 環境啟動 Navide 時對話紀錄遺失問題，並在恢復舊 Session 時自動繼承面板 `auto_name` 標籤。',
        'en-US':
          'Transcript protection & session auto-name inheritance: fixed transcript loss when launching inside Claude/Grok environments, and carried `auto_name` labels on session resumes.',
      },
    ],
  },
  {
    version: '0.1.78',
    title: {
      'zh-TW': '對話記錄遺失修復、跨工作區訊息持久化與 CLI 後端一家一檔重構',
      'en-US': 'Transcript-loss fix, cross-workspace message persistence & per-vendor CLI backend',
    },
    highlights: [
      {
        'zh-TW':
          '修復無聲對話遺失：從 Claude Code 環境裡啟動 Navide 時，分格會繼承子 session 標記而靜默停寫對話記錄，重啟後分格變空白。後端現於啟動時剝除該標記（並防禦 Grok 同型標記），對話記錄保證落盤。',
        'en-US':
          'Fixed silent transcript loss: launching Navide from inside a Claude Code environment made panes inherit a child-session marker and silently stop writing transcripts (blank panes after restart). The backend now strips the marker at startup (plus Grok’s equivalents), so transcripts always persist.',
      },
      {
        'zh-TW':
          '跨工作區 CLI 訊息升級：訊息紀錄改用 SQLite v2 結構持久化、跨工作區外送追蹤與重連補水，並新增狀態列公告面板與版本/時鐘顯示。',
        'en-US':
          'Cross-workspace CLI messaging upgrade: message logs persist in a SQLite v2 schema with outbound tracking and reconnect hydration, plus a new status-bar announcements panel and version/clock chips.',
      },
      {
        'zh-TW':
          '終端效能與架構整併：PTY 生命週期改用獨立執行緒池並一次汲取讀取緩衝（長輸出更順）；後端 CLI 程式碼完成「一家一檔」重構（12 家各自獨立模組 + 統一 registry），新增 CLI 支援從此只需一個檔案。',
        'en-US':
          'Terminal performance & architecture: PTY lifecycle moved to an isolated thread pool with drained reads (smoother long outputs); the CLI backend finished its one-file-per-vendor refactor (12 self-contained vendor modules + a single registry), so adding a CLI now takes one file.',
      },
    ],
  },
  {
    version: '0.1.77',
    title: {
      'zh-TW': '三方 Git 衝突解決面板、預設外部編輯器路由與 DebugModal 診斷視窗',
      'en-US': '3-way Git conflict resolution pane, default external editor routing & DebugModal diagnostics',
    },
    highlights: [
      {
        'zh-TW':
          '三方 Git 衝突視覺化解決與外掛相容：新增 ConflictPane 能直接讀取 Git Index 三方 Merge Stages，高亮標記衝突解決與即時切換，並完全對映給外掛與獨立編輯器視窗。',
        'en-US':
          '3-way Git conflict resolution & plugin compatibility: added ConflictPane with direct Git Index merge stages reading, highlight resolve actions, and full mapping to plugins and standalone windows.',
      },
      {
        'zh-TW':
          '預設外部編輯器與快速鍵操作提升：可選擇 VS Code / Cursor 等為預設外部編輯器並支援開啟專案資料夾；新增 Ctrl+Tab 分格切換與 ⌘⇧L 系統診斷工具 DebugModal。',
        'en-US':
          'Default external editor & keybindings overhaul: choose VS Code or Cursor as your default editor with Open Folder support; added Ctrl+Tab pane cycling and ⌘⇧L DebugModal diagnostics.',
      },
      {
        'zh-TW':
          'CLI 訊息傳遞擴充與自動退避防禦：補齊 Grok、Kimi、Pi、Qwen 的訊息轉發與 Copilot/OpenCode/Kilo 的 Plan MCP 自動掛載，並新增 CLI 停滯 (Stall) 退避與帳號切換快取保護。',
        'en-US':
          'Expanded CLI messaging & stall protection: added turn-text messaging for Grok, Kimi, Pi, Qwen and Plan MCP wiring for Copilot/OpenCode/Kilo, plus CLI stall backoff and parked account cache preservation.',
      },
    ],
  },
  {
    version: '0.1.76',
    title: {
      'zh-TW': 'Claude CLI 用量讀取優化、自動更新 Pipeline 與安穩關機保護',
      'en-US': 'Claude CLI usage panel integration, update pipeline UI & robust app shutdown',
    },
    highlights: [
      {
        'zh-TW':
          'Claude CLI 直接面板讀取與帳號容錯：改由直接驅動 Claude CLI 內建用量面板讀取額度，徹底避免輪詢時 Token 旋轉問題，並能自動偵測被本機清空的失效憑證。',
        'en-US':
          'Claude CLI panel scraping & credential resilience: directly reads usage from Claude CLI without rotating OAuth refresh tokens, with automatic detection of wiped credentials.',
      },
      {
        'zh-TW':
          '自動更新 Pipeline 視覺化與確認還原：新增「檢查 ➔ 下載 ➔ 安裝」三階段進度條，並在更新安裝異常或逾時時自動復原使用者設定的「關閉 App 確認」視窗。',
        'en-US':
          'Visual update pipeline & quit confirmation recovery: added 3-stage update pipeline indicators and restored quit confirmation dialogs when an install fails or times out.',
      },
      {
        'zh-TW':
          '依賴安裝連鎖鏈與 Terminal IME 輸入優化：CLI 安裝對話框支援自動接續連鎖安裝步驟，並優化 Terminal 在輸入法 (IME) 及視窗切換時的 Focus 清除與狀態復原。',
        'en-US':
          'Sequential dependency installer & Terminal IME focus fixes: automated multi-step CLI dependency installation and resolved focus/IME state leakage during terminal pane disposal.',
      },
    ],
  },
  {
    version: '0.1.75',
    title: {
      'zh-TW': '跨工作區 Agent 通訊與定址系統',
      'en-US': 'Cross-workspace Agent addressing & inter-agent messaging',
    },
    highlights: [
      {
        'zh-TW':
          '跨工作區 CLI 定址與 MCP 工具：發布跨工作區通訊註冊表，將 CLI 訊息傳送包裝為 MCP 工具，實現跨視窗、跨工作區 Agent 之間的無縫對話。',
        'en-US':
          'Cross-workspace CLI addressing & MCP tools: introduced a global addressing registry exposing inter-agent messaging as MCP tools for cross-window collaboration.',
      },
      {
        'zh-TW':
          '拖曳分格 @ 定址輸入：支援將遠端視窗或頁籤分格直接拖曳至 "@" 提及輸入框，自動帶入其全區目標位址。',
        'en-US':
          'Drag-to-mention @ addressing: drag any remote pane onto the "@" mention box to automatically insert its fully qualified address.',
      },
      {
        'zh-TW':
          '環境初始化與 Plan 加載強化：改善全新安裝時的依賴安裝順序與錯誤呈現，並優化 Plan 文件讀取的後端等待流程。',
        'en-US':
          'Onboarding & Plan loading fixes: refined dependency bootstrap ordering and plan document loading readiness.',
      },
    ],
  },
  {
    version: '0.1.74',
    title: {
      'zh-TW': 'Tasker 排程引擎與人性化 Cron 表達式文字',
      'en-US': 'Tasker scheduling engine & human-readable cron descriptions',
    },
    highlights: [
      {
        'zh-TW':
          'Cron 定時與循環任務：後端排程服務升級，支援 Cron 表達式定時觸發、單次與循環 Timer、以及 Max Iterations 最大執行次數限制。',
        'en-US':
          'Cron scheduling & recurring tasks: backend execution engine now supports cron expressions, one-shot/recurring timers, and max iteration bounds.',
      },
      {
        'zh-TW':
          'Tasker 控制介面：Tasker 面板新增直覺的 Cron 排程輸入框，動態顯示人性化中文/英文時間描述（例如「每 5 分鐘」）。',
        'en-US':
          'Tasker schedule UI: added intuitive cron controls with real-time human-readable time descriptions (e.g. "Every 5 minutes").',
      },
      {
        'zh-TW':
          '背景 Timer 邊界保護：強化背景排程 Timer 綁定與早期終止機制，確保逾時排程不佔用背景資源。',
        'en-US':
          'Protected background timers: hardened background timer binding and early termination to ensure idle schedules do not leak resources.',
      },
    ],
  },
  {
    version: '0.1.73',
    title: {
      'zh-TW': '模組化 CLI Agent 面板與互動能力全面升級',
      'en-US': 'Modular CLI Agent panel & interactive PTY capabilities',
    },
    highlights: [
      {
        'zh-TW':
          '全新 AiCliDock 面板：全面替換原本純文字 Chat 介面，為 mini-IDE、Git 與 Plans 外掛視窗帶入完全互動式、功能齊全的 CLI Agent 面板。',
        'en-US':
          'New AiCliDock panel: replaces legacy plain-text chat with a fully interactive CLI agent panel across mini-IDE, Git, and Plans windows.',
      },
      {
        'zh-TW':
          '外掛 PTY 互動能力管道：允許外掛視窗順暢呼叫互動式 PTY 能力，享受同主視窗級別的 Agent 互動與終端呈現。',
        'en-US':
          'Plugin PTY capability broker: pipes interactive PTY capabilities through the broker to grant plugin windows full main-window agent power.',
      },
      {
        'zh-TW':
          '後端架構輕量化：完全移除舊版 AI Chat 後端介面，專注於高效能、高穩定的原生 CLI Agent Engine。',
        'en-US':
          'Lightweight backend architecture: retired legacy AI chat backend surfaces to focus on high-performance native CLI agent engines.',
      },
    ],
  },
  {
    version: '0.1.72',
    title: {
      'zh-TW': '獨立視窗 AI 面板整合與極速終端回應',
      'en-US': 'Embedded AI chat in standalone windows & ultra-fast terminal response',
    },
    highlights: [
      {
        'zh-TW':
          '獨立視窗內建 AI Chat 面板：Git 與 Plan 獨立視窗全新整合 AI Chat 右側面板，並支援直接拖曳（Drag & Drop）Git 變更檔案列至終端機。',
        'en-US':
          'Embedded AI Chat in standalone windows: Git & Plan windows now feature an embedded AI Chat panel and support dragging file rows to terminals.',
      },
      {
        'zh-TW':
          'Git 視窗 Editorial Calm 介面重構：採用雜誌感簡潔視覺設計與折疊卡片排版，大幅提升工作區狀態與 Diff 閱讀舒適度。',
        'en-US':
          'Git window Editorial Calm redesign: fresh magazine-style layout and collapsible cards for cleaner working tree and diff reading.',
      },
      {
        'zh-TW':
          '終端機打字延遲大幅降低：優化 CLI 高速輸出時的輸入快取機制，打字回應與動態渲染更加順暢無卡頓。',
        'en-US':
          'Reduced typing latency: optimized input caching during heavy CLI streaming for smoother typing and dynamic rendering.',
      },
    ],
  },
  {
    version: '0.1.71',
    title: {
      'zh-TW': '終端隱藏頁籤渲染優化與 AI Chat CLI 引擎',
      'en-US': 'Hidden terminal tab rendering & CLI-driven AI chat',
    },
    highlights: [
      {
        'zh-TW':
          '隱藏頁籤終端尺寸快取：快取並持久化 Terminal 最佳行列尺寸，解決背景或開機還原時啟動 PTY 輸出繪製過窄且無法拉寬的問題。',
        'en-US':
          'Hidden terminal dimension caching: persists terminal dimensions so background PTYs start at realistic layout widths instead of narrow defaults.',
      },
      {
        'zh-TW':
          'AI Chat 改由 CLI 驅動：AI 聊天視窗改由底層 CLI Engine 驅動，大幅提升回應速度、並能自動回收僵死或孤兒 subprocess。',
        'en-US':
          'CLI-driven AI Chat: AI chat frontend now runs on the native CLI engine for higher stability, automatic orphan cleanup, and better resilience.',
      },
      {
        'zh-TW':
          'Git 獨立視窗與體驗改善：重構 Git 獨立視窗側邊欄為折疊卡片介面，修復 Cmd+C 終端複製、右鍵選取菜單與 Mouse-tracking 拖曳選取。',
        'en-US':
          'Git window & terminal UX: reworked Git window sidebar into collapsible cards, fixed Cmd+C terminal copying, context menu, and mouse text selection.',
      },
    ],
  },
  {
    version: '0.1.70',
    title: {
      'zh-TW': '多帳號憑證管理與系統穩定度提升',
      'en-US': 'Multi-account credentials & stability improvements',
    },
    highlights: [
      {
        'zh-TW':
          '多帳號憑證整合：CLI 憑證統一保管於真實 Home 目錄，支援帳號快速 Swap 切換，Codex 登入憑證自動提升至全域共享。',
        'en-US':
          'Unified multi-account credentials: CLI auth files now live in your real home directory with instant swap switching, and Codex logins auto-promote to shared auth.',
      },
      {
        'zh-TW':
          'CLI 重建安全防護：針對執行中的 CLI 按下 Rebuild/重構時增加二次確認彈窗，防止誤觸致使工作中 Task 中斷。',
        'en-US':
          'Safer CLI rebuilds: a confirmation dialog now protects running CLIs from accidental rebuilds while tasks are active.',
      },
      {
        'zh-TW':
          '獨立 Git 視窗與新手安裝優化：修復獨立 Git 視窗追蹤細節，並確保全新安裝時環境依賴檢測與自動安裝順暢完成。',
        'en-US':
          'Git window & onboarding fixes: refined follow-up interactions in standalone Git windows and hardened onboarding dependency setup.',
      },
    ],
  },
  {
    version: '0.1.69',
    title: {
      'zh-TW': '更新檢查更即時、滾輪捲動不再誤鎖 RUNNING 狀態',
      'en-US': 'More responsive update checks & scroll no longer latches the RUNNING badge',
    },
    highlights: [
      {
        'zh-TW':
          '自動更新檢查間隔由較長週期縮短為 30 分鐘，且開啟「自動檢查」時立刻重新檢查一次，不必等下一輪。',
        'en-US':
          'Background update checks now run every 30 minutes, and enabling auto-check re-checks immediately instead of waiting for the next cycle.',
      },
      {
        'zh-TW': '終端轉發的滾輪捲動不再被當成活動訊號，瀏覽歷史時 RUNNING 標籤不會被鎖住。',
        'en-US':
          'Wheel scrolls forwarded to the terminal no longer count as activity, so browsing history keeps the RUNNING badge from latching on.',
      },
      {
        'zh-TW': 'Agent 歷史載入時，對已無對應分格的項目補上移除時間戳，時間欄位不再空白。',
        'en-US':
          'Agent History stamps a removal time on load for entries with no live pane, so their timestamp column is no longer blank.',
      },
    ],
  },
  {
    version: '0.1.68',
    title: {
      'zh-TW': '儲存架構升級：更快、更可靠',
      'en-US': 'Storage upgrade: faster and more reliable',
    },
    highlights: [
      {
        'zh-TW':
          '你的設定、token 用量與工作區資料已自動搬入資料庫（SQLite）。搬移在首次啟動時自動完成，所有資料原樣保留，無需任何操作。',
        'en-US':
          'Your settings, token usage and workspace data now live in a database (SQLite). The move happens automatically on first launch — everything is preserved, nothing to do.',
      },
      {
        'zh-TW':
          '大幅降低磁碟寫入：token 記帳從每 10 秒重寫一份大檔，改為只寫入變動的部分（約 30 倍減少）。',
        'en-US':
          'Far less disk churn: token accounting now writes only what changed instead of rewriting a large file every 10 seconds (~30x less I/O).',
      },
      {
        'zh-TW':
          '舊的 JSON 檔案會保留為 *.migrated-v1 備份，不會被刪除。',
        'en-US':
          'Your old JSON files are kept as *.migrated-v1 backups — nothing is deleted.',
      },
    ],
    note: {
      'zh-TW':
        '注意：若你之後改回安裝舊版本，App 會像全新安裝一樣看不到既有資料（資料並未消失——把 *.migrated-v1 檔案改回原名即可還原）。',
      'en-US':
        'Note: if you later downgrade to an older version, the app will look freshly installed (your data is not lost — rename the *.migrated-v1 files back to restore it).',
    },
  },
  {
    version: '0.1.67',
    title: {
      'zh-TW': '儲存空間監控與安全清理、Claude 憑證跨目錄複製修復與終端效能調校',
      'en-US': 'Storage monitor with guarded cleanup, Claude credential fix & terminal performance',
    },
    highlights: [
      {
        'zh-TW':
          '設定新增 Storage 分頁：檢視各項資料佔用的空間並進行清理，清理只會動它能證明無人使用的資料（Codex 分格 home 等），live 資料受保護。',
        'en-US':
          'New Storage tab in Settings: see what is using disk and reclaim it. Cleanup only offers data it can prove no pane still references (stale Codex pane homes and the like) — live data is protected.',
      },
      {
        'zh-TW':
          '憑證修復：停止跨 config 目錄複製 Claude token（切帳號後舊分格顯示 Login expired 的根因），改由該 Profile 自己的 home 讀取登入狀態；aider 每個分格也有各自的對話歷史檔。',
        'en-US':
          'Credential fixes: stopped copying Claude tokens across config dirs (the root cause of “Login expired” on older panes after an account switch) and read a managed profile’s login from its own home; aider panes now get their own chat-history file.',
      },
      {
        'zh-TW':
          '終端與效能：修復 RUNNING 標籤中途誤閃 idle、localStorage 滿時靜默丟失 scrollback、--resume 產生的重複 PTY；PTY 每次喚醒改讀整個 viewport，token 匯入改為五分鐘合併並只追加變動日誌。',
        'en-US':
          'Terminal & performance: fixed the RUNNING badge flickering to idle mid-task, scrollback silently dropped when localStorage is full, and the duplicate PTY a --resume spawn left behind; PTY wakeups now repaint a whole viewport and token ingestion coalesces into a five-minute window with an append-only delta log.',
      },
    ],
  },
  {
    version: '0.1.66',
    title: {
      'zh-TW': '多家 CLI 額度偵測、帳號切換器餘額顯示與 Agent SPAWN 開面板',
      'en-US': 'Quota detection for more CLIs, per-account remaining quota & agent SPAWN blocks',
    },
    highlights: [
      {
        'zh-TW':
          '額度偵測擴充至 opencode、qwen、kilo、pi、copilot、cursor 等供應商，帳號切換器直接顯示每個帳號的剩餘額度。',
        'en-US':
          'Quota fetchers added for opencode, qwen, kilo, pi, copilot and cursor, with each account’s remaining quota shown right in the account switcher.',
      },
      {
        'zh-TW': 'CLI Agent 可用 SPAWN 區塊直接開出新的 CLI 分格，把工作交給另一個 agent。',
        'en-US':
          'CLI agents can open new CLI panes themselves via SPAWN blocks, handing work off to another agent.',
      },
      {
        'zh-TW':
          'CLI 還原可設定為延遲載入（開啟時才起 CLI）；Claude Profile Home 改以執行中狀態優先播種，避免舊快照覆蓋剛刷新的 token。',
        'en-US':
          'CLI restore can be configured to load lazily (a CLI starts when you open it), and Claude profile homes seed runtime-first so an old snapshot can no longer overwrite a freshly refreshed token.',
      },
    ],
  },
  {
    version: '0.1.65',
    title: {
      'zh-TW': '我們更名為「Navide」',
      'en-US': 'We’re now “Navide”',
    },
    highlights: [
      {
        'zh-TW':
          '應用程式已從「Navide (Agent-Team)」更名為「Navide」。這是同一個 App，你的資料與設定都不受影響。',
        'en-US':
          'The app was renamed from “Navide (Agent-Team)” to “Navide”. It’s the same app — your data and settings are untouched.',
      },
      {
        'zh-TW': 'macOS 自動更新已修復（先前一個打包問題會讓更新失敗）。',
        'en-US':
          'macOS auto-update now installs correctly — a packaging issue that broke updates has been fixed.',
      },
    ],
    note: {
      'zh-TW':
        '若這次更新後 App 沒有自動重新開啟，請從「應用程式」再開一次即可；之後的更新會自動重啟。',
      'en-US':
        'If the app didn’t reopen by itself after this update, just launch it again from Applications — future updates relaunch automatically.',
    },
  },
]

/** The announcement authored for a specific version, if any. */
export function whatsNewFor(version: string): WhatsNewEntry | undefined {
  return WHATS_NEW.find((entry) => entry.version === version)
}

/** Compare two X.Y.Z versions. An empty/blank string sorts as the oldest. */
export function cmpSemver(a: string, b: string): number {
  const pa = a.split('.')
  const pb = b.split('.')
  for (let i = 0; i < 3; i++) {
    const d = (Number(pa[i]) || 0) - (Number(pb[i]) || 0)
    if (d !== 0) return d < 0 ? -1 : 1
  }
  return 0
}

/**
 * The announcement to show on startup: the newest entry the user hasn't seen
 * yet whose version has actually shipped (i.e. seenVersion < entry.version <=
 * currentVersion). This lets an announcement be authored under the version the
 * change happened in — it still fires for anyone whose update jumps past it,
 * even though the module itself only ships from the next release on. Returns
 * null when there is nothing to show.
 */
export function pickWhatsNew(
  currentVersion: string,
  seenVersion: string,
): WhatsNewEntry | null {
  if (!currentVersion) return null
  const unseen = WHATS_NEW.filter(
    (entry) =>
      cmpSemver(entry.version, seenVersion) > 0 &&
      cmpSemver(entry.version, currentVersion) <= 0,
  )
  if (unseen.length === 0) return null
  return unseen.reduce((newest, entry) =>
    cmpSemver(entry.version, newest.version) > 0 ? entry : newest,
  )
}

/**
 * The entry Help → What's New reopens. A shipped build reopens the newest one
 * it is running (seen or not); a dev build runs the last released version
 * from package.json while the notes for the next one are being written, so
 * it reopens the newest entry authored — that is the one being tried out.
 */
export function pickWhatsNewOnDemand(currentVersion: string, dev: boolean): WhatsNewEntry | null {
  if (dev) return pickWhatsNew('999999.0.0', '')
  return pickWhatsNew(currentVersion, '')
}

/** Resolve localized text. A later UI language falls back to en-US; every
 *  other locale falls back to the default locale (zh-TW) then en-US. */
export function pickText(text: WhatsNewText, locale: string): string {
  const own = (text as Record<string, string | undefined>)[locale]
  if (own !== undefined) return own
  if (isBetaUiLocale(locale)) return text['en-US'] ?? text['zh-TW'] ?? ''
  return text['zh-TW'] ?? text['en-US'] ?? ''
}
