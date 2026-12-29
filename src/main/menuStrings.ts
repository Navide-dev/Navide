import { LEGAL_LABELS } from '../shared/legalLinks'
import type { LegalRoute } from '../shared/legalLinks'
import type { DeveloperMenuItem } from '../shared/marketplaceDeveloper'
import { hostStrings, type HostStringTable } from './hostLocale'

/**
 * Native application-menu strings, one table per supported locale.
 *
 * Main has no i18n of its own and cannot borrow the renderer's: vue-i18n needs
 * `navigator.language` and the settings cache, neither of which exists here,
 * `tsconfig.node.json` does not list `packages/plugin-ui` (a composite project
 * rejects an import from outside its file list), and the locale JSONs are
 * hundreds of KB each — a heavy price for the two dozen strings below, none of which
 * have a key over there anyway.
 *
 * The wording is not invented where the renderer already settled on one, so
 * the same action reads the same in both surfaces:
 *   Copy → action.copy, Settings… → action.settings,
 *   New Window → settings.keybindings.cmd.workbench_action_newWindow,
 *   Reload Window → settings.keybindings.cmd.workbench_action_reloadWindow,
 *   Pipeline Manager → label.pipeline-manager, Resource Manager → resource.title,
 *   Turn Stats → turn-stats.title, Privacy → settings.p2p.legal-privacy,
 *   Boundaries → settings.p2p.legal-boundaries.
 *
 * Items carrying an Electron `role` are absent on purpose. Their labels come
 * from Chromium in the SYSTEM locale, and Electron has no API to re-localize
 * them — so on an English system a zh-TW menu reads as a mix, which is the
 * accepted cost of leaving Undo/Cut/Paste/Quit worded the way every other app
 * on that machine words them.
 */
export interface MenuStrings {
  file: string
  edit: string
  view: string
  window: string
  copy: string
  settings: string
  checkUpdates: string
  lockNow: string
  newWindow: string
  openWorkspace: string
  openRecent: string
  noRecentWorkspaces: string
  pickWorkspace: string
  useFolder: string
  createWorkspace: string
  workspaceName: string
  create: string
  reloadWindow: string
  pipelineManager: string
  resourceManager: string
  turnStats: string
  tokenMonitor: string
  reopenClosedWindow: string
  recentlyClosedWindows: string
  noRecentlyClosedWindows: string
  /** A closed window's menu label: its workspace and how many more it held. */
  windowWithOthers: (name: string, count: number) => string
  repo: string
  reportIssue: string
  shortcuts: string
  whatsNew: string
  welcomeTour: string
  developers: Record<DeveloperMenuItem, string>
  legal: Record<LegalRoute, string>
}

export const MENU_STRINGS: HostStringTable<MenuStrings> = {
  'en-US': {
    file: 'File',
    edit: 'Edit',
    view: 'View',
    window: 'Window',
    copy: 'Copy',
    settings: 'Settings…',
    checkUpdates: 'Check for Updates…',
    lockNow: 'Lock Now',
    newWindow: 'New Window',
    openWorkspace: 'Open Workspace…',
    openRecent: 'Open Recent',
    noRecentWorkspaces: 'No Recent Workspaces',
    pickWorkspace: 'Pick workspace folder',
    useFolder: 'Use this folder',
    createWorkspace: 'Create workspace folder',
    workspaceName: 'Workspace name:',
    create: 'Create',
    reloadWindow: 'Reload Window',
    pipelineManager: 'Pipeline Manager',
    resourceManager: 'Resource Manager',
    turnStats: 'Turn Stats',
    tokenMonitor: 'Token Monitor',
    reopenClosedWindow: 'Reopen Closed Window',
    recentlyClosedWindows: 'Recently Closed Windows',
    noRecentlyClosedWindows: 'No Recently Closed Windows',
    windowWithOthers: (name, count) => `${name} + ${count} more`,
    repo: 'Navide on GitHub',
    reportIssue: 'Report an Issue…',
    shortcuts: 'Keyboard Shortcuts',
    whatsNew: 'What’s New…',
    welcomeTour: 'First-Run Tour…',
    developers: {
      title: 'Developers',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Navide Plugin Development Guide',
      'plugin-development-v2': 'Navide Plugin API v2 Reference',
      'marketplace-publishing': 'Publishing to the Navide Marketplace',
      'developer-settings': 'Developer Settings…',
      testplace: 'Testplace…'
    },
    // The legal table is the one place those titles are written; English reads
    // them straight from it rather than keeping a second copy in step.
    legal: LEGAL_LABELS
  },
  'ja-JP': {
    file: 'ファイル',
    edit: '編集',
    view: '表示',
    window: 'ウィンドウ',
    copy: 'コピー',
    settings: '設定…',
    checkUpdates: 'アップデートを確認…',
    lockNow: '今すぐロック',
    newWindow: '新しいウィンドウ',
    openWorkspace: 'ワークスペースを開く…',
    openRecent: '最近使用した項目を開く',
    noRecentWorkspaces: '最近使用したワークスペースはありません',
    pickWorkspace: 'ワークスペースのフォルダーを選択',
    useFolder: 'このフォルダーを使用',
    createWorkspace: 'ワークスペースのフォルダーを作成',
    workspaceName: 'ワークスペース名：',
    create: '作成',
    reloadWindow: 'ウィンドウを再読み込み',
    pipelineManager: 'パイプライン管理',
    resourceManager: 'リソース管理',
    turnStats: 'ターン別使用量',
    tokenMonitor: 'トークンモニター',
    reopenClosedWindow: '閉じたウィンドウを開き直す',
    recentlyClosedWindows: '最近閉じたウィンドウ',
    noRecentlyClosedWindows: '最近閉じたウィンドウはありません',
    windowWithOthers: (name, count) => `${name} ほか ${count} 件`,
    repo: 'GitHub で Navide を見る',
    reportIssue: '問題を報告…',
    shortcuts: 'キーボードショートカット',
    whatsNew: '新機能…',
    welcomeTour: 'はじめてのツアー…',
    developers: {
      title: '開発者',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Navide プラグイン開発ガイド',
      'plugin-development-v2': 'Navide プラグイン API v2 リファレンス',
      'marketplace-publishing': 'Navide マーケットプレイスへの公開',
      'developer-settings': '開発者設定…',
      testplace: 'Testplace…'
    },
    legal: {
      privacy: 'プライバシー',
      security: 'セキュリティポリシー',
      'code-of-conduct': '行動規範',
      boundaries: '利用上の制限',
      licenses: 'ライセンス',
      legal: '法的情報'
    }
  },
  'zh-TW': {
    file: '檔案',
    edit: '編輯',
    view: '檢視',
    window: '視窗',
    copy: '複製',
    settings: '設定…',
    checkUpdates: '檢查更新…',
    lockNow: '立即鎖定',
    newWindow: '開新視窗',
    openWorkspace: '開啟工作區…',
    openRecent: '開啟最近使用',
    noRecentWorkspaces: '沒有最近使用的工作區',
    pickWorkspace: '選擇工作區資料夾',
    useFolder: '使用此資料夾',
    createWorkspace: '建立工作區資料夾',
    workspaceName: '工作區名稱：',
    create: '建立',
    reloadWindow: '重新載入視窗',
    pipelineManager: '流程管理',
    resourceManager: '資源控管',
    turnStats: '每輪消耗',
    tokenMonitor: 'Token 監看',
    reopenClosedWindow: '重新打開剛關閉的視窗',
    recentlyClosedWindows: '最近關閉的視窗',
    noRecentlyClosedWindows: '沒有最近關閉的視窗',
    windowWithOthers: (name, count) => `${name} 與其他 ${count} 個工作區`,
    repo: '在 GitHub 上的 Navide',
    reportIssue: '回報問題…',
    shortcuts: '鍵盤快捷鍵',
    whatsNew: '新版更新…',
    welcomeTour: '首次使用導覽…',
    developers: {
      title: '開發者',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Navide 外掛開發指南',
      'plugin-development-v2': 'Navide 外掛 API v2 參考',
      'marketplace-publishing': '發佈到 Navide 市集',
      'developer-settings': '開發者設定…',
      testplace: 'Testplace…'
    },
    // The pages themselves are served in English; these label the entrance,
    // not the destination's language, and Settings already says 隱私權 for the
    // same link — a menu reading "Privacy" next to it is the real mismatch.
    legal: {
      privacy: '隱私權',
      security: '安全性政策',
      'code-of-conduct': '行為準則',
      boundaries: '使用界線',
      licenses: '授權條款',
      legal: '法律資訊'
    }
  },
  'zh-CN': {
    file: '文件',
    edit: '编辑',
    view: '查看',
    window: '窗口',
    copy: '复制',
    settings: '设置…',
    checkUpdates: '检查更新…',
    lockNow: '立即锁定',
    newWindow: '开新窗口',
    openWorkspace: '打开工作区…',
    openRecent: '打开最近使用',
    noRecentWorkspaces: '没有最近使用的工作区',
    pickWorkspace: '选择工作区文件夹',
    useFolder: '使用此文件夹',
    createWorkspace: '创建工作区文件夹',
    workspaceName: '工作区名称：',
    create: '创建',
    reloadWindow: '重新加载窗口',
    pipelineManager: '流程管理',
    resourceManager: '资源控管',
    turnStats: '每轮消耗',
    tokenMonitor: 'Token 监看',
    reopenClosedWindow: '重新打开刚关闭的窗口',
    recentlyClosedWindows: '最近关闭的窗口',
    noRecentlyClosedWindows: '没有最近关闭的窗口',
    windowWithOthers: (name, count) => `${name} 与其他 ${count} 个工作区`,
    repo: '在 GitHub 上的 Navide',
    reportIssue: '报告问题…',
    shortcuts: '键盘快捷键',
    whatsNew: '新版更新…',
    welcomeTour: '首次使用导览…',
    developers: {
      title: '开发者',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Navide 插件开发指南',
      'plugin-development-v2': 'Navide 插件 API v2 参考',
      'marketplace-publishing': '发布到 Navide 市场',
      'developer-settings': '开发者设置…',
      testplace: 'Testplace…'
    },
    legal: {
      privacy: '隐私权',
      security: '安全性政策',
      'code-of-conduct': '行为准则',
      boundaries: '使用界线',
      licenses: '授权条款',
      legal: '法律信息'
    }
  },
  'ko-KR': {
    file: '파일',
    edit: '편집',
    view: '보기',
    window: '창',
    copy: '복사',
    settings: '설정…',
    checkUpdates: '업데이트 확인…',
    lockNow: '지금 잠그기',
    newWindow: '새 창',
    openWorkspace: '작업 영역 열기…',
    openRecent: '최근 항목 열기',
    noRecentWorkspaces: '최근 작업 영역 없음',
    pickWorkspace: '작업 영역 폴더 선택',
    useFolder: '이 폴더 사용',
    createWorkspace: '작업 영역 폴더 만들기',
    workspaceName: '작업 영역 이름:',
    create: '만들기',
    reloadWindow: '창 다시 로드',
    pipelineManager: 'Pipeline Manager',
    resourceManager: '리소스 관리자',
    turnStats: 'Turn Stats',
    tokenMonitor: 'Token Monitor',
    reopenClosedWindow: '닫은 창 다시 열기',
    recentlyClosedWindows: '최근에 닫은 창',
    noRecentlyClosedWindows: '최근에 닫은 창 없음',
    windowWithOthers: (name, count) => `${name} 외 작업 영역 ${count}개`,
    repo: 'GitHub의 Navide',
    reportIssue: '문제 신고…',
    shortcuts: '키보드 단축키',
    whatsNew: '새로운 기능…',
    welcomeTour: '처음 실행 둘러보기…',
    developers: {
      title: '개발자',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Navide 플러그인 개발 가이드',
      'plugin-development-v2': 'Navide 플러그인 API v2 참조',
      'marketplace-publishing': 'Navide 마켓플레이스에 게시하기',
      'developer-settings': '개발자 설정…',
      testplace: 'Testplace…'
    },
    legal: {
      privacy: '개인정보 보호',
      security: '보안 정책',
      'code-of-conduct': '행동 강령',
      boundaries: '범위',
      licenses: '라이선스',
      legal: '법적 고지'
    }
  },
  'de-DE': {
    file: 'Datei',
    edit: 'Bearbeiten',
    view: 'Ansicht',
    window: 'Fenster',
    copy: 'Kopieren',
    settings: 'Einstellungen …',
    checkUpdates: 'Nach Updates suchen …',
    lockNow: 'Jetzt sperren',
    newWindow: 'Neues Fenster',
    openWorkspace: 'Arbeitsbereich öffnen …',
    openRecent: 'Zuletzt verwendet',
    noRecentWorkspaces: 'Keine zuletzt verwendeten Arbeitsbereiche',
    pickWorkspace: 'Ordner für den Arbeitsbereich auswählen',
    useFolder: 'Diesen Ordner verwenden',
    createWorkspace: 'Ordner für den Arbeitsbereich anlegen',
    workspaceName: 'Name des Arbeitsbereichs:',
    create: 'Anlegen',
    reloadWindow: 'Fenster neu laden',
    pipelineManager: 'Pipeline Manager',
    resourceManager: 'Ressourcenverwaltung',
    turnStats: 'Turn Stats',
    tokenMonitor: 'Token Monitor',
    reopenClosedWindow: 'Geschlossenes Fenster wieder öffnen',
    recentlyClosedWindows: 'Zuletzt geschlossene Fenster',
    noRecentlyClosedWindows: 'Keine zuletzt geschlossenen Fenster',
    windowWithOthers: (name, count) => `${name} + ${count} weitere`,
    repo: 'Navide auf GitHub',
    reportIssue: 'Problem melden …',
    shortcuts: 'Tastenkombinationen',
    whatsNew: 'Neuigkeiten …',
    welcomeTour: 'Einführungstour …',
    developers: {
      title: 'Entwickler',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Entwicklungsleitfaden für Navide-Plug-ins',
      'plugin-development-v2': 'Referenz zur Navide-Plug-in-API v2',
      'marketplace-publishing': 'Im Navide Marketplace veröffentlichen',
      'developer-settings': 'Entwicklereinstellungen …',
      testplace: 'Testplace …'
    },
    legal: {
      privacy: 'Datenschutz',
      security: 'Sicherheitsrichtlinie',
      'code-of-conduct': 'Verhaltenskodex',
      boundaries: 'Grenzen',
      licenses: 'Lizenzen',
      legal: 'Rechtliches'
    }
  },
  'fr-FR': {
    file: 'Fichier',
    edit: 'Édition',
    view: 'Présentation',
    window: 'Fenêtre',
    copy: 'Copier',
    settings: 'Paramètres…',
    checkUpdates: 'Rechercher des mises à jour…',
    lockNow: 'Verrouiller maintenant',
    newWindow: 'Nouvelle fenêtre',
    openWorkspace: 'Ouvrir un espace de travail…',
    openRecent: 'Ouvrir un élément récent',
    noRecentWorkspaces: 'Aucun espace de travail récent',
    pickWorkspace: 'Choisir le dossier de l’espace de travail',
    useFolder: 'Utiliser ce dossier',
    createWorkspace: 'Créer le dossier de l’espace de travail',
    workspaceName: 'Nom de l’espace de travail :',
    create: 'Créer',
    reloadWindow: 'Recharger la fenêtre',
    pipelineManager: 'Pipeline Manager',
    resourceManager: 'Resource Manager',
    turnStats: 'Turn Stats',
    tokenMonitor: 'Token Monitor',
    reopenClosedWindow: 'Rouvrir la fenêtre fermée',
    recentlyClosedWindows: 'Fenêtres récemment fermées',
    noRecentlyClosedWindows: 'Aucune fenêtre récemment fermée',
    windowWithOthers: (name, count) => `${name} + ${count} de plus`,
    repo: 'Navide sur GitHub',
    reportIssue: 'Signaler un problème…',
    shortcuts: 'Raccourcis clavier',
    whatsNew: 'Nouveautés…',
    welcomeTour: 'Visite de prise en main…',
    developers: {
      title: 'Développeurs',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Guide de développement des plugins Navide',
      'plugin-development-v2': 'Référence de l’API v2 des plugins Navide',
      'marketplace-publishing': 'Publier sur Navide Marketplace',
      'developer-settings': 'Paramètres développeur…',
      testplace: 'Testplace…'
    },
    legal: {
      privacy: 'Confidentialité',
      security: 'Politique de sécurité',
      'code-of-conduct': 'Code de conduite',
      boundaries: 'Limites',
      licenses: 'Licences',
      legal: 'Mentions légales'
    }
  },
  'es-ES': {
    file: 'Archivo',
    edit: 'Edición',
    view: 'Ver',
    window: 'Ventana',
    copy: 'Copiar',
    settings: 'Ajustes…',
    checkUpdates: 'Buscar actualizaciones…',
    lockNow: 'Bloquear ahora',
    newWindow: 'Nueva ventana',
    openWorkspace: 'Abrir área de trabajo…',
    openRecent: 'Abrir reciente',
    noRecentWorkspaces: 'No hay áreas de trabajo recientes',
    pickWorkspace: 'Elegir la carpeta del área de trabajo',
    useFolder: 'Usar esta carpeta',
    createWorkspace: 'Crear la carpeta del área de trabajo',
    workspaceName: 'Nombre del área de trabajo:',
    create: 'Crear',
    reloadWindow: 'Recargar ventana',
    pipelineManager: 'Pipeline Manager',
    resourceManager: 'Administrador de recursos',
    turnStats: 'Turn Stats',
    tokenMonitor: 'Token Monitor',
    reopenClosedWindow: 'Reabrir ventana cerrada',
    recentlyClosedWindows: 'Ventanas cerradas recientemente',
    noRecentlyClosedWindows: 'No hay ventanas cerradas recientemente',
    windowWithOthers: (name, count) => `${name} y ${count} más`,
    repo: 'Navide en GitHub',
    reportIssue: 'Informar de un problema…',
    shortcuts: 'Atajos de teclado',
    whatsNew: 'Novedades…',
    welcomeTour: 'Recorrido inicial…',
    developers: {
      title: 'Desarrolladores',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Guía de desarrollo de complementos de Navide',
      'plugin-development-v2': 'Referencia de la API v2 de complementos de Navide',
      'marketplace-publishing': 'Publicar en Navide Marketplace',
      'developer-settings': 'Ajustes de desarrollador…',
      testplace: 'Testplace…'
    },
    legal: {
      privacy: 'Privacidad',
      security: 'Política de seguridad',
      'code-of-conduct': 'Código de conducta',
      boundaries: 'Límites',
      licenses: 'Licencias',
      legal: 'Aviso legal'
    }
  },
  'pt-BR': {
    file: 'Arquivo',
    edit: 'Editar',
    view: 'Visualizar',
    window: 'Janela',
    copy: 'Copiar',
    settings: 'Configurações…',
    checkUpdates: 'Verificar atualizações…',
    lockNow: 'Bloquear agora',
    newWindow: 'Nova janela',
    openWorkspace: 'Abrir workspace…',
    openRecent: 'Abrir recente',
    noRecentWorkspaces: 'Nenhum workspace recente',
    pickWorkspace: 'Escolher a pasta do workspace',
    useFolder: 'Usar esta pasta',
    createWorkspace: 'Criar a pasta do workspace',
    workspaceName: 'Nome do workspace:',
    create: 'Criar',
    reloadWindow: 'Recarregar janela',
    pipelineManager: 'Pipeline Manager',
    resourceManager: 'Resource Manager',
    turnStats: 'Turn Stats',
    tokenMonitor: 'Token Monitor',
    reopenClosedWindow: 'Reabrir janela fechada',
    recentlyClosedWindows: 'Janelas fechadas recentemente',
    noRecentlyClosedWindows: 'Nenhuma janela fechada recentemente',
    windowWithOthers: (name, count) => `${name} e mais ${count}`,
    repo: 'Navide no GitHub',
    reportIssue: 'Relatar um problema…',
    shortcuts: 'Atalhos de teclado',
    whatsNew: 'Novidades…',
    welcomeTour: 'Tour inicial…',
    developers: {
      title: 'Desenvolvedores',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Guia de desenvolvimento de plug-ins do Navide',
      'plugin-development-v2': 'Referência da API v2 de plug-ins do Navide',
      'marketplace-publishing': 'Publicar no Navide Marketplace',
      'developer-settings': 'Configurações de desenvolvedor…',
      testplace: 'Testplace…'
    },
    legal: {
      privacy: 'Privacidade',
      security: 'Política de segurança',
      'code-of-conduct': 'Código de conduta',
      boundaries: 'Limites',
      licenses: 'Licenças',
      legal: 'Avisos legais'
    }
  },
  'ru-RU': {
    file: 'Файл',
    edit: 'Правка',
    view: 'Вид',
    window: 'Окно',
    copy: 'Копировать',
    settings: 'Настройки…',
    checkUpdates: 'Проверить обновления…',
    lockNow: 'Заблокировать',
    newWindow: 'Новое окно',
    openWorkspace: 'Открыть рабочую область…',
    openRecent: 'Открыть недавние',
    noRecentWorkspaces: 'Нет недавних рабочих областей',
    pickWorkspace: 'Выберите папку рабочей области',
    useFolder: 'Использовать эту папку',
    createWorkspace: 'Создать папку рабочей области',
    workspaceName: 'Название рабочей области:',
    create: 'Создать',
    reloadWindow: 'Перезагрузить окно',
    pipelineManager: 'Pipeline Manager',
    resourceManager: 'Диспетчер ресурсов',
    turnStats: 'Turn Stats',
    tokenMonitor: 'Token Monitor',
    reopenClosedWindow: 'Открыть закрытое окно снова',
    recentlyClosedWindows: 'Недавно закрытые окна',
    noRecentlyClosedWindows: 'Нет недавно закрытых окон',
    windowWithOthers: (name, count) => `${name} и ещё ${count}`,
    repo: 'Navide на GitHub',
    reportIssue: 'Сообщить о проблеме…',
    shortcuts: 'Сочетания клавиш',
    whatsNew: 'Что нового…',
    welcomeTour: 'Вводный тур…',
    developers: {
      title: 'Разработчикам',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Руководство по разработке плагинов Navide',
      'plugin-development-v2': 'Справочник по API v2 плагинов Navide',
      'marketplace-publishing': 'Публикация в Navide Marketplace',
      'developer-settings': 'Настройки разработчика…',
      testplace: 'Testplace…'
    },
    legal: {
      privacy: 'Конфиденциальность',
      security: 'Политика безопасности',
      'code-of-conduct': 'Правила поведения',
      boundaries: 'Границы',
      licenses: 'Лицензии',
      legal: 'Правовая информация'
    }
  },
  'vi-VN': {
    file: 'Tệp',
    edit: 'Sửa',
    view: 'Xem',
    window: 'Cửa sổ',
    copy: 'Sao chép',
    settings: 'Cài đặt…',
    checkUpdates: 'Kiểm tra cập nhật…',
    lockNow: 'Khóa ngay',
    newWindow: 'Cửa sổ mới',
    openWorkspace: 'Mở workspace…',
    openRecent: 'Mở gần đây',
    noRecentWorkspaces: 'Không có workspace gần đây',
    pickWorkspace: 'Chọn thư mục workspace',
    useFolder: 'Dùng thư mục này',
    createWorkspace: 'Tạo thư mục workspace',
    workspaceName: 'Tên workspace:',
    create: 'Tạo',
    reloadWindow: 'Tải lại cửa sổ',
    pipelineManager: 'Pipeline Manager',
    resourceManager: 'Resource Manager',
    turnStats: 'Turn Stats',
    tokenMonitor: 'Token Monitor',
    reopenClosedWindow: 'Mở lại cửa sổ vừa đóng',
    recentlyClosedWindows: 'Cửa sổ đã đóng gần đây',
    noRecentlyClosedWindows: 'Không có cửa sổ nào đóng gần đây',
    windowWithOthers: (name, count) => `${name} và ${count} workspace khác`,
    repo: 'Navide trên GitHub',
    reportIssue: 'Báo cáo sự cố…',
    shortcuts: 'Phím tắt',
    whatsNew: 'Có gì mới…',
    welcomeTour: 'Hướng dẫn lần đầu…',
    developers: {
      title: 'Nhà phát triển',
      'build-for-navide': 'Build for Navide',
      'plugin-development': 'Hướng dẫn phát triển plugin Navide',
      'plugin-development-v2': 'Tài liệu tham khảo API v2 của plugin Navide',
      'marketplace-publishing': 'Đăng lên Navide Marketplace',
      'developer-settings': 'Cài đặt nhà phát triển…',
      testplace: 'Testplace…'
    },
    legal: {
      privacy: 'Quyền riêng tư',
      security: 'Chính sách bảo mật',
      'code-of-conduct': 'Quy tắc ứng xử',
      boundaries: 'Giới hạn',
      licenses: 'Giấy phép',
      legal: 'Pháp lý'
    }
  }
}

/** The menu strings for a locale, en-US when it has no table yet. */
export function menuStringsFor(locale: string): MenuStrings {
  return hostStrings(MENU_STRINGS, locale)
}
