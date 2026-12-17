import type { CredentialPromptStrings } from '../../shared/credentialPrompt'
import { hostStrings, type HostStringTable, type SupportedLocale } from '../hostLocale'

/** The sign-in dialog's strings, in every UI locale. */
export const CREDENTIAL_PROMPT_STRINGS: HostStringTable<CredentialPromptStrings> & Record<SupportedLocale, CredentialPromptStrings> = {
  'en-US': {
    title: 'Secure credential storage',
    subtitle: 'Enter password',
    site: 'Website',
    username: 'User name',
    usernamePlaceholder: 'Email',
    password: 'Password',
    showPassword: 'Show password',
    hidePassword: 'Hide password',
    save: 'Save to secure credential storage',
    saveUnavailable: 'This computer has no secure storage, so this sign-in is entered but not saved.',
    cancel: 'Cancel',
    enter: 'Enter',
    close: 'Close',
  },
  'zh-TW': {
    title: '安全憑證儲存空間',
    subtitle: '輸入密碼',
    site: '網站',
    username: '用戶名稱',
    usernamePlaceholder: 'Email',
    password: '密碼',
    showPassword: '顯示密碼',
    hidePassword: '隱藏密碼',
    save: '儲存到安全的憑證儲存空間',
    saveUnavailable: '這台電腦沒有安全的儲存空間，這次只會輸入，不會儲存。',
    cancel: '取消',
    enter: '輸入',
    close: '關閉',
  },
  'zh-CN': {
    title: '安全凭据存储空间',
    subtitle: '输入密码',
    site: '网站',
    username: '用户名',
    usernamePlaceholder: '电子邮箱',
    password: '密码',
    showPassword: '显示密码',
    hidePassword: '隐藏密码',
    save: '保存到安全的凭据存储空间',
    saveUnavailable: '这台电脑没有安全的存储空间，这次只会输入，不会保存。',
    cancel: '取消',
    enter: '输入',
    close: '关闭',
  },
  'ja-JP': {
    title: '安全な認証情報ストレージ',
    subtitle: 'パスワードを入力',
    site: 'ウェブサイト',
    username: 'ユーザー名',
    usernamePlaceholder: 'メールアドレス',
    password: 'パスワード',
    showPassword: 'パスワードを表示',
    hidePassword: 'パスワードを隠す',
    save: '安全な認証情報ストレージに保存',
    saveUnavailable: 'このコンピュータには安全な保存先がないため、今回は入力のみで保存しません。',
    cancel: 'キャンセル',
    enter: '入力',
    close: '閉じる',
  },
  'ko-KR': {
    title: '안전한 자격 증명 저장소',
    subtitle: '비밀번호 입력',
    site: '웹사이트',
    username: '사용자 이름',
    usernamePlaceholder: '이메일',
    password: '비밀번호',
    showPassword: '비밀번호 표시',
    hidePassword: '비밀번호 숨기기',
    save: '안전한 자격 증명 저장소에 저장',
    saveUnavailable: '이 컴퓨터에는 안전한 저장소가 없어 이번에는 입력만 하고 저장하지 않습니다.',
    cancel: '취소',
    enter: '입력',
    close: '닫기',
  },
  'de-DE': {
    title: 'Sicherer Anmeldedatenspeicher',
    subtitle: 'Passwort eingeben',
    site: 'Website',
    username: 'Benutzername',
    usernamePlaceholder: 'E-Mail',
    password: 'Passwort',
    showPassword: 'Passwort anzeigen',
    hidePassword: 'Passwort verbergen',
    save: 'Im sicheren Anmeldedatenspeicher sichern',
    saveUnavailable: 'Dieser Computer hat keinen sicheren Speicher. Die Anmeldung wird eingegeben, aber nicht gesichert.',
    cancel: 'Abbrechen',
    enter: 'Eingeben',
    close: 'Schließen',
  },
  'fr-FR': {
    title: 'Stockage sécurisé des identifiants',
    subtitle: 'Saisir le mot de passe',
    site: 'Site web',
    username: 'Nom d’utilisateur',
    usernamePlaceholder: 'E-mail',
    password: 'Mot de passe',
    showPassword: 'Afficher le mot de passe',
    hidePassword: 'Masquer le mot de passe',
    save: 'Enregistrer dans le stockage sécurisé des identifiants',
    saveUnavailable: 'Cet ordinateur n’a pas de stockage sécurisé : l’identifiant est saisi mais pas enregistré.',
    cancel: 'Annuler',
    enter: 'Saisir',
    close: 'Fermer',
  },
  'es-ES': {
    title: 'Almacenamiento seguro de credenciales',
    subtitle: 'Introduce la contraseña',
    site: 'Sitio web',
    username: 'Nombre de usuario',
    usernamePlaceholder: 'Correo electrónico',
    password: 'Contraseña',
    showPassword: 'Mostrar contraseña',
    hidePassword: 'Ocultar contraseña',
    save: 'Guardar en el almacenamiento seguro de credenciales',
    saveUnavailable: 'Este equipo no tiene almacenamiento seguro, así que se introduce pero no se guarda.',
    cancel: 'Cancelar',
    enter: 'Introducir',
    close: 'Cerrar',
  },
  'pt-BR': {
    title: 'Armazenamento seguro de credenciais',
    subtitle: 'Digite a senha',
    site: 'Site',
    username: 'Nome de usuário',
    usernamePlaceholder: 'E-mail',
    password: 'Senha',
    showPassword: 'Mostrar senha',
    hidePassword: 'Ocultar senha',
    save: 'Salvar no armazenamento seguro de credenciais',
    saveUnavailable: 'Este computador não tem armazenamento seguro, então o login é preenchido, mas não salvo.',
    cancel: 'Cancelar',
    enter: 'Inserir',
    close: 'Fechar',
  },
  'ru-RU': {
    title: 'Защищённое хранилище учётных данных',
    subtitle: 'Введите пароль',
    site: 'Сайт',
    username: 'Имя пользователя',
    usernamePlaceholder: 'Эл. почта',
    password: 'Пароль',
    showPassword: 'Показать пароль',
    hidePassword: 'Скрыть пароль',
    save: 'Сохранить в защищённом хранилище учётных данных',
    saveUnavailable: 'На этом компьютере нет защищённого хранилища, поэтому данные будут введены, но не сохранены.',
    cancel: 'Отмена',
    enter: 'Ввести',
    close: 'Закрыть',
  },
  'vi-VN': {
    title: 'Kho lưu trữ thông tin đăng nhập an toàn',
    subtitle: 'Nhập mật khẩu',
    site: 'Trang web',
    username: 'Tên người dùng',
    usernamePlaceholder: 'Email',
    password: 'Mật khẩu',
    showPassword: 'Hiện mật khẩu',
    hidePassword: 'Ẩn mật khẩu',
    save: 'Lưu vào kho lưu trữ thông tin đăng nhập an toàn',
    saveUnavailable: 'Máy tính này không có kho lưu trữ an toàn, nên lần này chỉ nhập, không lưu.',
    cancel: 'Hủy',
    enter: 'Nhập',
    close: 'Đóng',
  },
}

export function credentialPromptStrings(locale: string): CredentialPromptStrings {
  return hostStrings(CREDENTIAL_PROMPT_STRINGS, locale)
}

/** Proving presence before a saved sign-in is filled. `reason` completes
 *  "Navide is trying to …" in the Touch ID prompt; the rest is the desktop
 *  confirmation where Touch ID and Windows Hello are not available. */
export interface CredentialPresenceStrings {
  reason: string
  confirmMessage: string
  allow: string
  cancel: string
}

export const CREDENTIAL_PRESENCE_STRINGS: HostStringTable<CredentialPresenceStrings> & Record<SupportedLocale, CredentialPresenceStrings> = {
  'en-US': { reason: 'fill in your saved sign-in for {origin}', confirmMessage: 'Fill in your saved sign-in for {origin}?', allow: 'Fill in', cancel: 'Cancel' },
  'zh-TW': { reason: '填入你為 {origin} 儲存的帳密', confirmMessage: '要填入你為 {origin} 儲存的帳密嗎？', allow: '填入', cancel: '取消' },
  'zh-CN': { reason: '填入你为 {origin} 保存的账号密码', confirmMessage: '要填入你为 {origin} 保存的账号密码吗？', allow: '填入', cancel: '取消' },
  'ja-JP': { reason: '{origin} 用に保存したログイン情報を入力', confirmMessage: '{origin} 用に保存したログイン情報を入力しますか？', allow: '入力', cancel: 'キャンセル' },
  'ko-KR': { reason: '{origin}에 저장한 로그인 정보 입력', confirmMessage: '{origin}에 저장한 로그인 정보를 입력할까요?', allow: '입력', cancel: '취소' },
  'de-DE': { reason: 'deine für {origin} gesicherte Anmeldung eintragen', confirmMessage: 'Deine für {origin} gesicherte Anmeldung eintragen?', allow: 'Eintragen', cancel: 'Abbrechen' },
  'fr-FR': { reason: 'remplir l’identifiant enregistré pour {origin}', confirmMessage: 'Remplir l’identifiant enregistré pour {origin} ?', allow: 'Remplir', cancel: 'Annuler' },
  'es-ES': { reason: 'rellenar el inicio de sesión guardado para {origin}', confirmMessage: '¿Rellenar el inicio de sesión guardado para {origin}?', allow: 'Rellenar', cancel: 'Cancelar' },
  'pt-BR': { reason: 'preencher o login salvo para {origin}', confirmMessage: 'Preencher o login salvo para {origin}?', allow: 'Preencher', cancel: 'Cancelar' },
  'ru-RU': { reason: 'ввести сохранённые данные входа для {origin}', confirmMessage: 'Ввести сохранённые данные входа для {origin}?', allow: 'Ввести', cancel: 'Отмена' },
  'vi-VN': { reason: 'điền thông tin đăng nhập đã lưu cho {origin}', confirmMessage: 'Điền thông tin đăng nhập đã lưu cho {origin}?', allow: 'Điền', cancel: 'Hủy' },
}

export function credentialPresenceStrings(locale: string, origin: string): CredentialPresenceStrings {
  const s = hostStrings(CREDENTIAL_PRESENCE_STRINGS, locale)
  return { ...s, reason: s.reason.replace('{origin}', origin), confirmMessage: s.confirmMessage.replace('{origin}', origin) }
}

/** Proving presence before Settings deletes a saved sign-in. */
export const CREDENTIAL_REMOVE_PRESENCE_STRINGS: HostStringTable<CredentialPresenceStrings> & Record<SupportedLocale, CredentialPresenceStrings> = {
  'en-US': { reason: 'delete your saved sign-in for {origin}', confirmMessage: 'Delete your saved sign-in for {origin}?', allow: 'Delete', cancel: 'Cancel' },
  'zh-TW': { reason: '刪除你為 {origin} 儲存的帳密', confirmMessage: '要刪除你為 {origin} 儲存的帳密嗎？', allow: '刪除', cancel: '取消' },
  'zh-CN': { reason: '删除你为 {origin} 保存的账号密码', confirmMessage: '要删除你为 {origin} 保存的账号密码吗？', allow: '删除', cancel: '取消' },
  'ja-JP': { reason: '{origin} 用に保存したログイン情報を削除', confirmMessage: '{origin} 用に保存したログイン情報を削除しますか？', allow: '削除', cancel: 'キャンセル' },
  'ko-KR': { reason: '{origin}에 저장한 로그인 정보 삭제', confirmMessage: '{origin}에 저장한 로그인 정보를 삭제할까요?', allow: '삭제', cancel: '취소' },
  'de-DE': { reason: 'deine für {origin} gesicherte Anmeldung löschen', confirmMessage: 'Deine für {origin} gesicherte Anmeldung löschen?', allow: 'Löschen', cancel: 'Abbrechen' },
  'fr-FR': { reason: 'supprimer l’identifiant enregistré pour {origin}', confirmMessage: 'Supprimer l’identifiant enregistré pour {origin} ?', allow: 'Supprimer', cancel: 'Annuler' },
  'es-ES': { reason: 'eliminar el inicio de sesión guardado para {origin}', confirmMessage: '¿Eliminar el inicio de sesión guardado para {origin}?', allow: 'Eliminar', cancel: 'Cancelar' },
  'pt-BR': { reason: 'excluir o login salvo para {origin}', confirmMessage: 'Excluir o login salvo para {origin}?', allow: 'Excluir', cancel: 'Cancelar' },
  'ru-RU': { reason: 'удалить сохранённые данные входа для {origin}', confirmMessage: 'Удалить сохранённые данные входа для {origin}?', allow: 'Удалить', cancel: 'Отмена' },
  'vi-VN': { reason: 'xóa thông tin đăng nhập đã lưu cho {origin}', confirmMessage: 'Xóa thông tin đăng nhập đã lưu cho {origin}?', allow: 'Xóa', cancel: 'Hủy' },
}

export function credentialRemovePresenceStrings(locale: string, origin: string): CredentialPresenceStrings {
  const s = hostStrings(CREDENTIAL_REMOVE_PRESENCE_STRINGS, locale)
  return { ...s, reason: s.reason.replace('{origin}', origin), confirmMessage: s.confirmMessage.replace('{origin}', origin) }
}
