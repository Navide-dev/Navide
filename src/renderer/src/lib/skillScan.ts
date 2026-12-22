/** The static scan of a skill's files, as the backend reports it. */
export interface SkillScanFinding {
  rule: string
  level: 'high' | 'notice'
  path: string
  /** 0: about the file itself, not a line in it. */
  line: number
  excerpt: string
}

export interface SkillScan {
  digest: string
  findings: SkillScanFinding[]
  high: number
  /** Some files were too large, or too many, to check. */
  partial: boolean
}

/** An installed skill's scan, with what the user did about it. */
export interface InstalledSkillScan extends SkillScan {
  real_path: string
  /** Every path the skill is listed under. */
  paths: string[]
  reviewed: boolean
  /** Reviewed once, and edited since. */
  changed: boolean
}
