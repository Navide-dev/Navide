// 0.2.43 #2b: the one step that grants publishing rights when the Marketplace
// developer sign-in reuses the Navide Cloud account. It is a native dialog
// shown by the main process, so no renderer page and no agent tool (ui_invoke
// included) can press it; the Registry still checks the account is an approved
// developer and a member of the namespace.
import type { MessageBoxOptions } from 'electron'
import { hostStrings, type HostStringTable } from '../hostLocale'
import type { PublishConfirmRequest } from './developerAccount'

interface PublishConfirmStrings {
  message: string
  detail: string
  grant: string
  cancel: string
}

export const PUBLISH_CONFIRM_STRINGS: HostStringTable<PublishConfirmStrings> = {
  'en-US': {
    message: 'Allow this Navide to publish plugins as you?',
    detail: 'Navide Cloud account: {account}\n\nNavide will be able to sign and upload plugin versions to the Navide Marketplace under the namespace you choose. The Marketplace still checks that you are an approved developer of that namespace. You can sign out under Settings > Navide Marketplace > Developer at any time.',
    grant: 'Allow as {namespace}',
    cancel: 'Cancel',
  },
  'zh-TW': {
    message: '允許這台 Navide 以你的身分發佈外掛？',
    detail: 'Navide Cloud 帳號：{account}\n\nNavide 將能以你選的 namespace，簽署並上傳外掛版本到 Navide Marketplace。Marketplace 仍會確認你是該 namespace 的已核准開發者。隨時可在「設定 > Navide Marketplace > 開發者」登出。',
    grant: '以 {namespace} 允許',
    cancel: '取消',
  },
  'ja-JP': {
    message: 'この Navide があなたとしてプラグインを公開することを許可しますか？',
    detail: 'Navide Cloud アカウント：{account}\n\n選択した namespace で、Navide がプラグインのバージョンに署名して Navide Marketplace にアップロードできるようになります。Marketplace は引き続き、その namespace の承認済み開発者であることを確認します。「設定 > Navide Marketplace > 開発者」でいつでもサインアウトできます。',
    grant: '{namespace} として許可',
    cancel: 'キャンセル',
  },
  'zh-CN': {
    message: '允许这台 Navide 以你的身份发布插件？',
    detail: 'Navide Cloud 账号：{account}\n\nNavide 将能以你选的命名空间，签名并上传插件版本到 Navide 市场。市场仍会确认你是该命名空间的已批准开发者。随时可在“设置 > Navide 市场 > 开发者”退出登录。',
    grant: '以 {namespace} 允许',
    cancel: '取消',
  },
  'ko-KR': {
    message: '이 Navide가 내 이름으로 플러그인을 게시하도록 허용할까요?',
    detail: 'Navide Cloud 계정: {account}\n\nNavide가 선택한 네임스페이스로 플러그인 버전에 서명하고 Navide 마켓플레이스에 업로드할 수 있게 돼요. 마켓플레이스는 여전히 그 네임스페이스의 승인된 개발자인지 확인해요. 설정 > Navide 마켓플레이스 > 개발자에서 언제든지 로그아웃할 수 있어요.',
    grant: '{namespace}(으)로 허용',
    cancel: '취소',
  },
  'de-DE': {
    message: 'Diesem Navide erlauben, Plug-ins in Ihrem Namen zu veröffentlichen?',
    detail: 'Navide-Cloud-Konto: {account}\n\nNavide kann dann unter dem von Ihnen gewählten Namespace Plug-in-Versionen signieren und in den Navide Marketplace hochladen. Der Marketplace prüft weiterhin, ob Sie ein zugelassener Entwickler dieses Namespace sind. Sie können sich jederzeit unter Einstellungen > Navide Marketplace > Entwickler abmelden.',
    grant: 'Als {namespace} erlauben',
    cancel: 'Abbrechen',
  },
  'fr-FR': {
    message: 'Autoriser ce Navide à publier des plugins en votre nom ?',
    detail: 'Compte Navide Cloud : {account}\n\nNavide pourra signer des versions de plugins et les envoyer sur Navide Marketplace sous l’espace de noms que vous choisissez. La Marketplace vérifie toujours que vous êtes un développeur approuvé de cet espace de noms. Vous pouvez vous déconnecter à tout moment dans Paramètres > Navide Marketplace > Développeur.',
    grant: 'Autoriser en tant que {namespace}',
    cancel: 'Annuler',
  },
  'es-ES': {
    message: '¿Permitir que este Navide publique complementos en tu nombre?',
    detail: 'Cuenta de Navide Cloud: {account}\n\nNavide podrá firmar versiones de complementos y subirlas al Navide Marketplace con el espacio de nombres que elijas. El Marketplace sigue comprobando que eres un desarrollador aprobado de ese espacio de nombres. Puedes cerrar sesión en cualquier momento en Ajustes > Navide Marketplace > Desarrollador.',
    grant: 'Permitir como {namespace}',
    cancel: 'Cancelar',
  },
  'pt-BR': {
    message: 'Permitir que este Navide publique plug-ins em seu nome?',
    detail: 'Conta do Navide Cloud: {account}\n\nO Navide poderá assinar versões de plug-ins e enviá-las ao Navide Marketplace com o namespace que você escolher. O Marketplace continua verificando se você é um desenvolvedor aprovado desse namespace. Você pode sair a qualquer momento em Configurações > Navide Marketplace > Desenvolvedor.',
    grant: 'Permitir como {namespace}',
    cancel: 'Cancelar',
  },
  'ru-RU': {
    message: 'Разрешить этому Navide публиковать плагины от вашего имени?',
    detail: 'Аккаунт Navide Cloud: {account}\n\nNavide сможет подписывать версии плагинов и загружать их в Navide Marketplace в выбранном вами пространстве имён. Marketplace по-прежнему проверяет, что вы одобренный разработчик этого пространства имён. Выйти можно в любой момент в разделе Настройки > Navide Marketplace > Разработчик.',
    grant: 'Разрешить как {namespace}',
    cancel: 'Отмена',
  },
  'vi-VN': {
    message: 'Cho phép Navide này đăng plugin với tư cách của bạn?',
    detail: 'Tài khoản Navide Cloud: {account}\n\nNavide sẽ có thể ký và tải các phiên bản plugin lên Navide Marketplace dưới không gian tên bạn chọn. Marketplace vẫn kiểm tra rằng bạn là nhà phát triển đã được chấp thuận của không gian tên đó. Bạn có thể đăng xuất bất cứ lúc nào trong Cài đặt > Navide Marketplace > Nhà phát triển.',
    grant: 'Cho phép với tên {namespace}',
    cancel: 'Hủy',
  },
}

/** The dialog for `request`, and the namespace a pressed button grants (null: cancelled). */
export function publishConfirmDialog(
  request: PublishConfirmRequest,
  locale: string,
): { options: MessageBoxOptions; namespaceFor: (response: number) => string | null } {
  const strings = hostStrings(PUBLISH_CONFIRM_STRINGS, locale)
  const account = request.accountName ? `${request.accountName} (${request.memberId})` : request.memberId
  const buttons = [...request.namespaces.map((namespace) => strings.grant.replace('{namespace}', namespace)), strings.cancel]
  const cancelId = buttons.length - 1
  return {
    options: {
      type: 'question',
      title: 'Navide',
      message: strings.message,
      detail: strings.detail.replace('{account}', account),
      buttons,
      // Cancel is the default and the Escape answer: granting takes a deliberate press.
      defaultId: cancelId,
      cancelId,
      noLink: true,
    },
    namespaceFor: (response) => (response >= 0 && response < cancelId ? request.namespaces[response] : null),
  }
}
