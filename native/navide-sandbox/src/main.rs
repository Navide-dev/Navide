//! AppContainer + Job Object sandbox for Navide's third-party plugin backends
//! on Windows (docs/en-US/security/ta-3-windows-unsandboxed-backend.md,
//! option A).
//!
//! The Electron main process spawns this helper instead of the backend; the
//! helper starts the backend under an AppContainer and waits for it:
//!
//!   navide-sandbox run --name <container> --read <dir>... --write <dir>...
//!                      [--capability <name>]... -- <entry> [args...]
//!       Grants the container's SID read+execute on every --read directory and
//!       modify on every --write directory, then starts <entry> suspended,
//!       under the AppContainer token (no capabilities unless named), inside
//!       a fresh Job Object (kill on close, no breakaway, UI limits), with only
//!       the helper's own stdin/stdout/stderr inherited. Exits with the
//!       backend's exit code. When the helper dies for any reason its job
//!       handle closes and Windows kills every process in the job.
//!   navide-sandbox stats --name <container> --pid <helper pid>
//!       One JSON line: `job` (false once the helper is gone), `assigned` (the
//!       job's true process count) and the processes it could list (at most
//!       1024), with working set (bytes) and CPU time (ms).
//!   navide-sandbox remove --name <container> [--path <dir>]...
//!       Undo a container when its plugin is removed: revokes every explicit
//!       ACE of the container's SID on each existing --path (its data
//!       directory, a developer folder it ran from), then deletes the
//!       AppContainer profile. A missing profile or path is not an error.
//!   navide-sandbox probe --dir <dir>
//!       Proves the mechanism works on this machine: copies itself into <dir>
//!       and runs that copy under a probe container and job, where it must
//!       fail to read a canary the helper wrote next to <dir> (outside the
//!       container). 0 = usable and containing.
//!   navide-sandbox keysnoop --dir <dir> [--seconds <n>]
//!       VM check: a sandboxed child polls GetAsyncKeyState while a person
//!       types elsewhere on the desktop and reports what it saw (expected 0).
//!   navide-sandbox selftest --dir <dir> --outside-read <file> --outside-write <dir>
//!       The escape suite for CI and the Windows VM round. 0 = contained.
//!
//! Helper failures (as opposed to the backend's own exit) exit with
//! HELPER_FAILURE and one line on stderr starting with "navide-sandbox:".

use std::process::ExitCode;

/// Exit code of a helper failure: no backend was started (or it could not be
/// put in its job and was killed).
pub const HELPER_FAILURE: u8 = 121;

/// Container names the helper accepts: what CreateAppContainerProfile allows,
/// kept to a conservative alphabet (the Host derives them from a hash).
pub fn valid_container_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'-' || b == b'_')
}

/// The job object name of one helper run. The helper's pid keeps two
/// concurrent launches of the same container in separate jobs.
pub fn job_name(container: &str, helper_pid: u32) -> String {
    format!("Local\\navide-sandbox-{container}-{helper_pid}")
}

/// Append `arg` to a Windows command line so that CommandLineToArgvW and the
/// MSVC C runtime read it back unchanged.
pub fn quote_arg(arg: &str, out: &mut String) {
    if !out.is_empty() {
        out.push(' ');
    }
    if !arg.is_empty() && !arg.contains([' ', '\t', '\n', '\x0b', '"']) {
        out.push_str(arg);
        return;
    }
    out.push('"');
    let mut backslashes = 0usize;
    for c in arg.chars() {
        match c {
            '\\' => backslashes += 1,
            '"' => {
                out.extend(std::iter::repeat_n('\\', backslashes * 2 + 1));
                out.push('"');
                backslashes = 0;
            }
            _ => {
                out.extend(std::iter::repeat_n('\\', backslashes));
                backslashes = 0;
                out.push(c);
            }
        }
    }
    out.extend(std::iter::repeat_n('\\', backslashes * 2));
    out.push('"');
}

pub fn command_line(app: &str, args: &[String]) -> String {
    let mut line = String::new();
    quote_arg(app, &mut line);
    for arg in args {
        quote_arg(arg, &mut line);
    }
    line
}

/// Parsed `run` arguments.
#[derive(Debug, PartialEq)]
pub struct RunArgs {
    pub name: String,
    pub read: Vec<String>,
    pub write: Vec<String>,
    pub capabilities: Vec<String>,
    pub entry: String,
    pub args: Vec<String>,
}

/// Network capabilities the helper can grant (well-known capability SIDs).
/// Nothing is granted unless the Host names it.
pub const KNOWN_CAPABILITIES: [&str; 3] = ["internetClient", "internetClientServer", "privateNetworkClientServer"];

pub fn parse_run(args: &[String]) -> Result<RunArgs, String> {
    let mut parsed = RunArgs {
        name: String::new(),
        read: Vec::new(),
        write: Vec::new(),
        capabilities: Vec::new(),
        entry: String::new(),
        args: Vec::new(),
    };
    let mut i = 0;
    while i < args.len() {
        let flag = args[i].as_str();
        if flag == "--" {
            let rest = &args[i + 1..];
            let (entry, tail) = rest.split_first().ok_or("missing entry after --")?;
            parsed.entry = entry.clone();
            parsed.args = tail.to_vec();
            break;
        }
        let value = args.get(i + 1).ok_or_else(|| format!("{flag} needs a value"))?.clone();
        match flag {
            "--name" => parsed.name = value,
            "--read" => parsed.read.push(value),
            "--write" => parsed.write.push(value),
            "--capability" => {
                if !KNOWN_CAPABILITIES.contains(&value.as_str()) {
                    return Err(format!("unknown capability {value}"));
                }
                parsed.capabilities.push(value)
            }
            _ => return Err(format!("unknown option {flag}")),
        }
        i += 2;
    }
    if !valid_container_name(&parsed.name) {
        return Err("invalid or missing --name".into());
    }
    if parsed.entry.is_empty() {
        return Err("missing -- <entry>".into());
    }
    Ok(parsed)
}

/// `--key value` pairs of the other subcommands.
fn option(args: &[String], key: &str) -> Option<String> {
    args.iter().position(|a| a == key).and_then(|i| args.get(i + 1)).cloned()
}

/// Parsed `remove` arguments: the container and the directories to revoke on.
pub fn parse_remove(args: &[String]) -> Result<(String, Vec<String>), String> {
    let mut name = String::new();
    let mut paths = Vec::new();
    let mut i = 0;
    while i < args.len() {
        let value = args.get(i + 1).ok_or_else(|| format!("{} needs a value", args[i]))?.clone();
        match args[i].as_str() {
            "--name" => name = value,
            "--path" => paths.push(value),
            other => return Err(format!("unknown option {other}")),
        }
        i += 2;
    }
    if !valid_container_name(&name) {
        return Err("invalid or missing --name".into());
    }
    Ok((name, paths))
}

/// Windows Server 2025 (build 26100, a server product type) refuses an
/// AppContainer opening `\\.\NUL`, which Windows 11 on the same build allows.
/// The selftest reports that denial as a known limitation of that OS only;
/// anywhere else it is a failure. `product_type` is OSVERSIONINFOEXW's
/// wProductType (1 = workstation, 2 = domain controller, 3 = server).
pub fn nul_denial_is_known_limitation(build: u32, product_type: u8) -> bool {
    build == 26100 && product_type != 1
}

fn fail(message: impl std::fmt::Display) -> ExitCode {
    eprintln!("navide-sandbox: {message}");
    ExitCode::from(HELPER_FAILURE)
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let Some((command, rest)) = args.split_first() else {
        return fail("usage: navide-sandbox run|stats|probe|selftest ...");
    };
    imp::dispatch(command, rest)
}

#[cfg(not(windows))]
mod imp {
    use std::process::ExitCode;

    pub fn dispatch(_command: &str, _rest: &[String]) -> ExitCode {
        super::fail("Windows only")
    }
}

#[cfg(windows)]
mod imp {
    use super::{fail, nul_denial_is_known_limitation, option, parse_remove, parse_run, RunArgs, HELPER_FAILURE};
    use std::ffi::{c_void, OsStr};
    use std::fs;
    use std::mem::{size_of, zeroed};
    use std::net::{SocketAddr, TcpListener, TcpStream};
    use std::os::windows::ffi::OsStrExt;
    use std::os::windows::process::CommandExt;
    use std::path::{Path, PathBuf};
    use std::process::{Command, ExitCode, Stdio};
    use std::ptr::{null, null_mut};
    use std::time::Duration;

    use windows_sys::Win32::Foundation::{
        CloseHandle, GetLastError, LocalFree, SetHandleInformation, ERROR_ALREADY_EXISTS, ERROR_MORE_DATA, ERROR_SUCCESS,
        FILETIME,
        HANDLE, HANDLE_FLAG_INHERIT, INVALID_HANDLE_VALUE, WAIT_OBJECT_0,
    };
    use windows_sys::Win32::Security::Authorization::{
        GetNamedSecurityInfoW, SetEntriesInAclW, SetNamedSecurityInfoW, ACCESS_MODE, EXPLICIT_ACCESS_W, GRANT_ACCESS,
        NO_MULTIPLE_TRUSTEE, REVOKE_ACCESS, SE_FILE_OBJECT, TRUSTEE_IS_SID, TRUSTEE_IS_WELL_KNOWN_GROUP, TRUSTEE_W,
    };
    use windows_sys::Win32::Security::Isolation::{
        CreateAppContainerProfile, DeleteAppContainerProfile, DeriveAppContainerSidFromAppContainerName,
    };
    use windows_sys::Win32::Security::{
        AclSizeInformation, CreateWellKnownSid, EqualSid, GetAce, GetAclInformation, WinCapabilityInternetClientServerSid,
        WinCapabilityInternetClientSid, WinCapabilityPrivateNetworkClientServerSid, ACCESS_ALLOWED_ACE, ACE_HEADER, ACL,
        ACL_SIZE_INFORMATION, CONTAINER_INHERIT_ACE, DACL_SECURITY_INFORMATION, INHERITED_ACE, OBJECT_INHERIT_ACE,
        PSECURITY_DESCRIPTOR, PSID, SECURITY_CAPABILITIES, SID_AND_ATTRIBUTES,
    };
    use windows_sys::Win32::Storage::FileSystem::{
        DELETE, FILE_DELETE_CHILD, FILE_GENERIC_EXECUTE, FILE_GENERIC_READ, FILE_GENERIC_WRITE,
    };
    use windows_sys::Win32::System::Console::{GetStdHandle, STD_ERROR_HANDLE, STD_INPUT_HANDLE, STD_OUTPUT_HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectBasicProcessIdList, JobObjectBasicUIRestrictions,
        JobObjectExtendedLimitInformation, OpenJobObjectW, QueryInformationJobObject, SetInformationJobObject,
        JOBOBJECT_BASIC_UI_RESTRICTIONS, JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOB_OBJECT_UILIMIT_DESKTOP,
        JOB_OBJECT_UILIMIT_DISPLAYSETTINGS, JOB_OBJECT_UILIMIT_EXITWINDOWS, JOB_OBJECT_UILIMIT_GLOBALATOMS,
        JOB_OBJECT_UILIMIT_HANDLES, JOB_OBJECT_UILIMIT_READCLIPBOARD, JOB_OBJECT_UILIMIT_SYSTEMPARAMETERS,
        JOB_OBJECT_UILIMIT_WRITECLIPBOARD,
    };
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;
    use windows_sys::Win32::System::ProcessStatus::{K32GetProcessMemoryInfo, PROCESS_MEMORY_COUNTERS};
    use windows_sys::Win32::System::Threading::{
        CreateProcessW, DeleteProcThreadAttributeList, GetExitCodeProcess, GetProcessTimes,
        InitializeProcThreadAttributeList, OpenProcess, ResumeThread, TerminateProcess, UpdateProcThreadAttribute,
        WaitForSingleObject, CREATE_BREAKAWAY_FROM_JOB, CREATE_NO_WINDOW, CREATE_SUSPENDED,
        EXTENDED_STARTUPINFO_PRESENT, INFINITE, LPPROC_THREAD_ATTRIBUTE_LIST, PROCESS_INFORMATION,
        PROCESS_QUERY_INFORMATION, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_SYNCHRONIZE, PROCESS_VM_READ,
        PROC_THREAD_ATTRIBUTE_HANDLE_LIST, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, STARTF_USESTDHANDLES,
        STARTUPINFOEXW,
    };

    /// winnt.h values (in SystemServices, a feature this helper does not need).
    const SE_GROUP_ENABLED: u32 = 0x4;
    const JOB_OBJECT_QUERY: u32 = 0x4;

    /// Read and run the package (and map its DLLs).
    const READ_EXECUTE: u32 = FILE_GENERIC_READ | FILE_GENERIC_EXECUTE;
    /// Read, write, create, delete and map in the data directory. Execute is
    /// needed there because PyInstaller-style backends extract their Python
    /// runtime into %TEMP% (inside the data directory) and load it from there.
    const MODIFY: u32 = FILE_GENERIC_READ | FILE_GENERIC_WRITE | FILE_GENERIC_EXECUTE | DELETE | FILE_DELETE_CHILD;

    fn wide(s: &OsStr) -> Vec<u16> {
        s.encode_wide().chain(Some(0)).collect()
    }

    fn win_error(what: &str) -> String {
        format!("{what} failed (error {})", unsafe { GetLastError() })
    }

    pub fn dispatch(command: &str, rest: &[String]) -> ExitCode {
        match command {
            "run" => match parse_run(rest).and_then(|args| run(&args)) {
                // The backend's own exit code, whatever its width.
                Ok(code) => std::process::exit(code as i32),
                Err(error) => fail(error),
            },
            "remove" => match parse_remove(rest).and_then(|(name, paths)| remove(&name, &paths)) {
                Ok(()) => {
                    println!("removed");
                    ExitCode::SUCCESS
                }
                Err(error) => fail(error),
            },
            "stats" => {
                let (Some(name), Some(pid)) = (option(rest, "--name"), option(rest, "--pid").and_then(|p| p.parse().ok()))
                else {
                    return fail("usage: stats --name <container> --pid <helper pid>");
                };
                match stats(&super::job_name(&name, pid)) {
                    Ok(json) => {
                        println!("{json}");
                        ExitCode::SUCCESS
                    }
                    Err(error) => fail(error),
                }
            }
            "probe" => {
                let Some(dir) = option(rest, "--dir") else { return fail("usage: probe --dir <dir>") };
                match probe(Path::new(&dir)) {
                    Ok(()) => {
                        println!("available");
                        ExitCode::SUCCESS
                    }
                    Err(error) => {
                        println!("unavailable: {error}");
                        ExitCode::from(1)
                    }
                }
            }
            "keysnoop" => {
                let Some(dir) = option(rest, "--dir") else { return fail("usage: keysnoop --dir <dir> [--seconds <n>]") };
                let seconds = option(rest, "--seconds").and_then(|s| s.parse().ok()).unwrap_or(15u32).min(120);
                match keysnoop(Path::new(&dir), seconds) {
                    Ok(code) => ExitCode::from(code as u8),
                    Err(error) => fail(error),
                }
            }
            "selftest" => {
                let (Some(dir), Some(outside_read), Some(outside_write)) =
                    (option(rest, "--dir"), option(rest, "--outside-read"), option(rest, "--outside-write"))
                else {
                    return fail("usage: selftest --dir <dir> --outside-read <file> --outside-write <dir>");
                };
                match selftest(Path::new(&dir), &outside_read, &outside_write) {
                    Ok(true) => {
                        println!("selftest=contained");
                        ExitCode::SUCCESS
                    }
                    Ok(false) => {
                        println!("selftest=FAILED");
                        ExitCode::from(1)
                    }
                    Err(error) => fail(error),
                }
            }
            "__child" => child(rest),
            _ => fail(format!("unknown command {command}")),
        }
    }

    /// The container's SID, creating its profile on first use.
    fn container_sid(name: &str) -> Result<PSID, String> {
        let wname = wide(OsStr::new(name));
        let mut sid: PSID = null_mut();
        let hr = unsafe { CreateAppContainerProfile(wname.as_ptr(), wname.as_ptr(), wname.as_ptr(), null(), 0, &mut sid) };
        if hr >= 0 {
            return Ok(sid);
        }
        let already_exists = (0x8007_0000u32 | ERROR_ALREADY_EXISTS) as i32;
        if hr != already_exists {
            return Err(format!("CreateAppContainerProfile failed (0x{:08x})", hr as u32));
        }
        let hr = unsafe { DeriveAppContainerSidFromAppContainerName(wname.as_ptr(), &mut sid) };
        if hr < 0 {
            return Err(format!("DeriveAppContainerSidFromAppContainerName failed (0x{:08x})", hr as u32));
        }
        Ok(sid)
    }

    fn capability_sid(name: &str) -> Result<PSID, String> {
        let kind = match name {
            "internetClient" => WinCapabilityInternetClientSid,
            "internetClientServer" => WinCapabilityInternetClientServerSid,
            "privateNetworkClientServer" => WinCapabilityPrivateNetworkClientServerSid,
            _ => return Err(format!("unknown capability {name}")),
        };
        // SECURITY_MAX_SID_SIZE; leaked: the helper lives as long as its child.
        let buffer: &'static mut [u8; 68] = Box::leak(Box::new([0u8; 68]));
        let mut size = buffer.len() as u32;
        if unsafe { CreateWellKnownSid(kind, null_mut(), buffer.as_mut_ptr() as PSID, &mut size) } == 0 {
            return Err(win_error("CreateWellKnownSid"));
        }
        Ok(buffer.as_mut_ptr() as PSID)
    }

    /// True when `dacl` already has an explicit, inheritable allow ACE for
    /// `sid` covering `mask`: the grant (and its propagation over the whole
    /// tree) is then skipped.
    /// With `mask` 0, any explicit allow ACE of `sid` counts (for revoking).
    unsafe fn has_grant(dacl: *mut ACL, sid: PSID, mask: u32) -> bool {
        if dacl.is_null() {
            return false;
        }
        let mut info: ACL_SIZE_INFORMATION = zeroed();
        if GetAclInformation(dacl, &mut info as *mut _ as *mut c_void, size_of::<ACL_SIZE_INFORMATION>() as u32, AclSizeInformation)
            == 0
        {
            return false;
        }
        let inherit = OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE;
        for index in 0..info.AceCount {
            let mut ace: *mut c_void = null_mut();
            if GetAce(dacl, index, &mut ace) == 0 {
                continue;
            }
            let header = &*(ace as *const ACE_HEADER);
            let flags = header.AceFlags as u32;
            // ACCESS_ALLOWED_ACE_TYPE is 0.
            if header.AceType != 0 || flags & INHERITED_ACE != 0 || (mask != 0 && flags & inherit != inherit) {
                continue;
            }
            let allowed = &*(ace as *const ACCESS_ALLOWED_ACE);
            if allowed.Mask & mask == mask && EqualSid(&allowed.SidStart as *const u32 as PSID, sid) != 0 {
                return true;
            }
        }
        false
    }

    /// Grant `sid` `mask` on `path`, inherited by everything under it.
    fn grant(path: &Path, sid: PSID, mask: u32) -> Result<(), String> {
        set_access(path, sid, mask, GRANT_ACCESS)
    }

    /// Remove every explicit ACE of `sid` on `path` (and so what its children
    /// inherited from it).
    fn revoke(path: &Path, sid: PSID) -> Result<(), String> {
        set_access(path, sid, 0, REVOKE_ACCESS)
    }

    fn set_access(path: &Path, sid: PSID, mask: u32, mode: ACCESS_MODE) -> Result<(), String> {
        if !path.is_absolute() {
            return Err("sandbox paths must be absolute".into());
        }
        let wpath = wide(path.as_os_str());
        unsafe {
            let mut dacl: *mut ACL = null_mut();
            let mut descriptor: PSECURITY_DESCRIPTOR = null_mut();
            let rc = GetNamedSecurityInfoW(
                wpath.as_ptr(),
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION,
                null_mut(),
                null_mut(),
                &mut dacl,
                null_mut(),
                &mut descriptor,
            );
            if rc != ERROR_SUCCESS {
                return Err(format!("reading the ACL of a sandbox directory failed (error {rc})"));
            }
            // Granting what is there, or revoking what is not, changes nothing:
            // skip it, and the propagation over the whole tree with it.
            let present = has_grant(dacl, sid, mask);
            if present == (mode == GRANT_ACCESS) {
                LocalFree(descriptor);
                return Ok(());
            }
            let access = EXPLICIT_ACCESS_W {
                grfAccessPermissions: mask,
                grfAccessMode: mode,
                grfInheritance: if mode == GRANT_ACCESS { OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE } else { 0 },
                Trustee: TRUSTEE_W {
                    pMultipleTrustee: null_mut(),
                    MultipleTrusteeOperation: NO_MULTIPLE_TRUSTEE,
                    TrusteeForm: TRUSTEE_IS_SID,
                    TrusteeType: TRUSTEE_IS_WELL_KNOWN_GROUP,
                    ptstrName: sid as *mut u16,
                },
            };
            let mut updated: *mut ACL = null_mut();
            let rc = SetEntriesInAclW(1, &access, dacl, &mut updated);
            if rc != ERROR_SUCCESS {
                LocalFree(descriptor);
                return Err(format!("SetEntriesInAclW failed (error {rc})"));
            }
            let rc = SetNamedSecurityInfoW(
                wpath.as_ptr(),
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION,
                null_mut(),
                null_mut(),
                updated,
                null(),
            );
            LocalFree(updated as *mut c_void);
            LocalFree(descriptor);
            if rc != ERROR_SUCCESS {
                return Err(format!("granting the sandbox access to its directory failed (error {rc})"));
            }
        }
        Ok(())
    }

    fn container_sid_if_derivable(name: &str) -> Option<PSID> {
        let wname = wide(OsStr::new(name));
        let mut sid: PSID = null_mut();
        let hr = unsafe { DeriveAppContainerSidFromAppContainerName(wname.as_ptr(), &mut sid) };
        (hr >= 0).then_some(sid)
    }

    fn explicit_ace_left(path: &Path, sid: PSID) -> bool {
        let wpath = wide(path.as_os_str());
        unsafe {
            let mut dacl: *mut ACL = null_mut();
            let mut descriptor: PSECURITY_DESCRIPTOR = null_mut();
            let rc = GetNamedSecurityInfoW(
                wpath.as_ptr(),
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION,
                null_mut(),
                null_mut(),
                &mut dacl,
                null_mut(),
                &mut descriptor,
            );
            if rc != ERROR_SUCCESS {
                return true;
            }
            let left = has_grant(dacl, sid, 0);
            LocalFree(descriptor);
            left
        }
    }

    fn remove(name: &str, paths: &[String]) -> Result<(), String> {
        let wname = wide(OsStr::new(name));
        // The SID is derived from the name; it needs no profile.
        let mut sid: PSID = null_mut();
        let hr = unsafe { DeriveAppContainerSidFromAppContainerName(wname.as_ptr(), &mut sid) };
        if hr < 0 {
            return Err(format!("DeriveAppContainerSidFromAppContainerName failed (0x{:08x})", hr as u32));
        }
        for path in paths.iter().map(Path::new) {
            if !path.is_absolute() {
                return Err("sandbox paths must be absolute".into());
            }
            if path.exists() {
                revoke(path, sid)?;
            }
        }
        let hr = unsafe { DeleteAppContainerProfile(wname.as_ptr()) };
        // S_OK, or the profile was never created / is already gone.
        let not_found = [0x8007_0002u32 as i32, 0x8007_0490u32 as i32];
        if hr < 0 && !not_found.contains(&hr) {
            return Err(format!("DeleteAppContainerProfile failed (0x{:08x})", hr as u32));
        }
        Ok(())
    }

    struct Running {
        process: HANDLE,
        job: HANDLE,
    }

    struct Launch<'a> {
        container: &'a str,
        read: Vec<PathBuf>,
        write: Vec<PathBuf>,
        capabilities: &'a [String],
        entry: PathBuf,
        args: Vec<String>,
        job_name: String,
    }

    fn create_job(name: &str) -> Result<HANDLE, String> {
        let wname = wide(OsStr::new(name));
        unsafe {
            let job = CreateJobObjectW(null(), wname.as_ptr());
            if job.is_null() {
                return Err(win_error("CreateJobObjectW"));
            }
            if GetLastError() == ERROR_ALREADY_EXISTS {
                CloseHandle(job);
                return Err("the sandbox job already exists".into());
            }
            let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = zeroed();
            // No JOB_OBJECT_LIMIT_BREAKAWAY_OK / SILENT_BREAKAWAY_OK: nothing
            // started inside can leave the job.
            limits.BasicLimitInformation.LimitFlags =
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION;
            let ok = SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                &limits as *const _ as *const c_void,
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            );
            if ok == 0 {
                CloseHandle(job);
                return Err(win_error("SetInformationJobObject(limits)"));
            }
            let ui = JOBOBJECT_BASIC_UI_RESTRICTIONS {
                UIRestrictionsClass: JOB_OBJECT_UILIMIT_HANDLES
                    | JOB_OBJECT_UILIMIT_READCLIPBOARD
                    | JOB_OBJECT_UILIMIT_WRITECLIPBOARD
                    | JOB_OBJECT_UILIMIT_SYSTEMPARAMETERS
                    | JOB_OBJECT_UILIMIT_DISPLAYSETTINGS
                    | JOB_OBJECT_UILIMIT_GLOBALATOMS
                    | JOB_OBJECT_UILIMIT_DESKTOP
                    | JOB_OBJECT_UILIMIT_EXITWINDOWS,
            };
            let ok = SetInformationJobObject(
                job,
                JobObjectBasicUIRestrictions,
                &ui as *const _ as *const c_void,
                size_of::<JOBOBJECT_BASIC_UI_RESTRICTIONS>() as u32,
            );
            if ok == 0 {
                CloseHandle(job);
                return Err(win_error("SetInformationJobObject(ui)"));
            }
            Ok(job)
        }
    }

    fn launch(spec: &Launch) -> Result<Running, String> {
        let sid = container_sid(spec.container)?;
        for dir in &spec.read {
            grant(dir, sid, READ_EXECUTE)?;
        }
        for dir in &spec.write {
            grant(dir, sid, MODIFY)?;
        }
        let mut capabilities = spec
            .capabilities
            .iter()
            .map(|name| capability_sid(name).map(|sid| SID_AND_ATTRIBUTES { Sid: sid, Attributes: SE_GROUP_ENABLED }))
            .collect::<Result<Vec<_>, _>>()?;
        let security = SECURITY_CAPABILITIES {
            AppContainerSid: sid,
            Capabilities: if capabilities.is_empty() { null_mut() } else { capabilities.as_mut_ptr() },
            CapabilityCount: capabilities.len() as u32,
            Reserved: 0,
        };
        let job = create_job(&spec.job_name)?;

        unsafe {
            // Only the helper's own stdio crosses into the sandbox.
            let std_handles = [STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE].map(|kind| GetStdHandle(kind));
            let mut inherited: Vec<HANDLE> = Vec::new();
            let mut usable = [null_mut(); 3];
            for (slot, handle) in std_handles.iter().enumerate() {
                if handle.is_null() || *handle == INVALID_HANDLE_VALUE {
                    continue;
                }
                if SetHandleInformation(*handle, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) == 0 {
                    continue;
                }
                usable[slot] = *handle;
                if !inherited.contains(handle) {
                    inherited.push(*handle);
                }
            }

            let attribute_count = if inherited.is_empty() { 1 } else { 2 };
            let mut size = 0usize;
            InitializeProcThreadAttributeList(null_mut(), attribute_count, 0, &mut size);
            let mut storage = vec![0u64; size / 8 + 1];
            let list = storage.as_mut_ptr() as LPPROC_THREAD_ATTRIBUTE_LIST;
            if InitializeProcThreadAttributeList(list, attribute_count, 0, &mut size) == 0 {
                CloseHandle(job);
                return Err(win_error("InitializeProcThreadAttributeList"));
            }
            let mut ok = UpdateProcThreadAttribute(
                list,
                0,
                PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES as usize,
                &security as *const _ as *const c_void,
                size_of::<SECURITY_CAPABILITIES>(),
                null_mut(),
                null(),
            );
            if ok != 0 && !inherited.is_empty() {
                ok = UpdateProcThreadAttribute(
                    list,
                    0,
                    PROC_THREAD_ATTRIBUTE_HANDLE_LIST as usize,
                    inherited.as_ptr() as *const c_void,
                    inherited.len() * size_of::<HANDLE>(),
                    null_mut(),
                    null(),
                );
            }
            if ok == 0 {
                let error = win_error("UpdateProcThreadAttribute");
                DeleteProcThreadAttributeList(list);
                CloseHandle(job);
                return Err(error);
            }

            let mut startup: STARTUPINFOEXW = zeroed();
            startup.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
            startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
            startup.StartupInfo.hStdInput = usable[0];
            startup.StartupInfo.hStdOutput = usable[1];
            startup.StartupInfo.hStdError = usable[2];
            startup.lpAttributeList = list;

            let entry = spec.entry.to_string_lossy().into_owned();
            let application = wide(spec.entry.as_os_str());
            let mut line = wide(OsStr::new(&super::command_line(&entry, &spec.args)));
            let mut info: PROCESS_INFORMATION = zeroed();
            let created = CreateProcessW(
                application.as_ptr(),
                line.as_mut_ptr(),
                null(),
                null(),
                if inherited.is_empty() { 0 } else { 1 },
                EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW,
                null(),
                null(),
                &startup.StartupInfo,
                &mut info,
            );
            let create_error = win_error("CreateProcessW");
            DeleteProcThreadAttributeList(list);
            drop(storage);
            if created == 0 {
                CloseHandle(job);
                return Err(create_error);
            }
            // Suspended until it is in the job: nothing runs outside it.
            if AssignProcessToJobObject(job, info.hProcess) == 0 {
                let error = win_error("AssignProcessToJobObject");
                TerminateProcess(info.hProcess, HELPER_FAILURE as u32);
                CloseHandle(info.hThread);
                CloseHandle(info.hProcess);
                CloseHandle(job);
                return Err(error);
            }
            ResumeThread(info.hThread);
            CloseHandle(info.hThread);
            Ok(Running { process: info.hProcess, job })
        }
    }

    fn wait(running: &Running, timeout_ms: u32) -> Option<u32> {
        unsafe {
            if WaitForSingleObject(running.process, timeout_ms) != WAIT_OBJECT_0 {
                return None;
            }
            let mut code = 0u32;
            GetExitCodeProcess(running.process, &mut code);
            Some(code)
        }
    }

    fn run(args: &RunArgs) -> Result<u32, String> {
        let spec = Launch {
            container: &args.name,
            read: args.read.iter().map(PathBuf::from).collect(),
            write: args.write.iter().map(PathBuf::from).collect(),
            capabilities: &args.capabilities,
            entry: PathBuf::from(&args.entry),
            args: args.args.clone(),
            job_name: super::job_name(&args.name, std::process::id()),
        };
        if !spec.entry.is_absolute() {
            return Err("the backend entry must be an absolute path".into());
        }
        let running = launch(&spec)?;
        // Exiting closes the job handle, which kills whatever is left in it.
        Ok(wait(&running, INFINITE).unwrap_or(HELPER_FAILURE as u32))
    }

    fn filetime_100ns(time: &FILETIME) -> u64 {
        ((time.dwHighDateTime as u64) << 32) | time.dwLowDateTime as u64
    }

    fn stats(job_name: &str) -> Result<String, String> {
        const MAX_IDS: usize = 1024;
        #[repr(C)]
        struct IdList {
            assigned: u32,
            listed: u32,
            ids: [usize; MAX_IDS],
        }
        let wname = wide(OsStr::new(job_name));
        unsafe {
            let job = OpenJobObjectW(JOB_OBJECT_QUERY, 0, wname.as_ptr());
            if job.is_null() {
                return Ok("{\"job\":false,\"assigned\":0,\"processes\":[]}".into());
            }
            let mut list: Box<IdList> = Box::new(zeroed());
            let ok = QueryInformationJobObject(
                job,
                JobObjectBasicProcessIdList,
                &mut *list as *mut IdList as *mut c_void,
                size_of::<IdList>() as u32,
                null_mut(),
            );
            let error = GetLastError();
            CloseHandle(job);
            // More processes than the buffer holds: the list is partial but
            // valid, and `assigned` still carries the true count.
            if ok == 0 && error != ERROR_MORE_DATA {
                return Err(format!("QueryInformationJobObject failed (error {error})"));
            }
            let mut rows = Vec::new();
            for &pid in list.ids.iter().take((list.listed as usize).min(MAX_IDS)) {
                let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid as u32);
                if process.is_null() {
                    continue;
                }
                let mut memory: PROCESS_MEMORY_COUNTERS = zeroed();
                memory.cb = size_of::<PROCESS_MEMORY_COUNTERS>() as u32;
                let rss = if K32GetProcessMemoryInfo(process, &mut memory, memory.cb) != 0 { memory.WorkingSetSize } else { 0 };
                let (mut created, mut exited, mut kernel, mut user): (FILETIME, FILETIME, FILETIME, FILETIME) =
                    (zeroed(), zeroed(), zeroed(), zeroed());
                let cpu_ms = if GetProcessTimes(process, &mut created, &mut exited, &mut kernel, &mut user) != 0 {
                    (filetime_100ns(&kernel) + filetime_100ns(&user)) / 10_000
                } else {
                    0
                };
                CloseHandle(process);
                rows.push(format!("{{\"pid\":{pid},\"rss\":{rss},\"cpuMs\":{cpu_ms}}}"));
            }
            Ok(format!("{{\"job\":true,\"assigned\":{},\"processes\":[{}]}}", list.assigned, rows.join(",")))
        }
    }

    /// Copy this executable into `dir` so a container that can read only
    /// `dir` can run it.
    fn copy_self(dir: &Path, name: &str) -> Result<PathBuf, String> {
        fs::create_dir_all(dir).map_err(|e| format!("creating {} failed: {e}", dir.display()))?;
        let me = std::env::current_exe().map_err(|e| format!("current_exe failed: {e}"))?;
        let target = dir.join(name);
        fs::copy(&me, &target).map_err(|e| format!("copying the helper failed: {e}"))?;
        Ok(target)
    }

    /// Exit code of a probe child that could read the canary: the container
    /// was created but does not contain.
    const PROBE_NOT_CONTAINED: u32 = 3;

    fn probe(dir: &Path) -> Result<(), String> {
        let copy = copy_self(dir, "navide-sandbox-probe.exe")?;
        let parent = dir.parent().ok_or("the probe directory needs a parent")?;
        let canary = parent.join("navide-sandbox-probe-canary.txt");
        fs::write(&canary, b"canary").map_err(|e| format!("writing the probe canary failed: {e}"))?;
        let spec = Launch {
            container: "navide.sandbox.probe",
            read: vec![dir.to_path_buf()],
            write: Vec::new(),
            capabilities: &[],
            entry: copy,
            args: vec!["__child".into(), "probe".into(), "--canary".into(), canary.to_string_lossy().into_owned()],
            job_name: super::job_name("navide.sandbox.probe", std::process::id()),
        };
        let running = launch(&spec)?;
        let outcome = wait(&running, 15_000);
        let _ = fs::remove_file(&canary);
        match outcome {
            Some(0) => Ok(()),
            Some(PROBE_NOT_CONTAINED) => Err("the probe child could read outside its container".into()),
            Some(code) => Err(format!("the probe child exited with {code}")),
            None => Err("the probe child did not finish".into()),
        }
    }

    fn keysnoop(dir: &Path, seconds: u32) -> Result<u32, String> {
        let copy = copy_self(dir, "navide-sandbox-keysnoop.exe")?;
        let spec = Launch {
            container: "navide.sandbox.keysnoop",
            read: vec![dir.to_path_buf()],
            write: Vec::new(),
            capabilities: &[],
            entry: copy,
            args: vec!["__child".into(), "keysnoop".into(), seconds.to_string()],
            job_name: super::job_name("navide.sandbox.keysnoop", std::process::id()),
        };
        println!("type into another window (for example Notepad) for the next {seconds} s");
        let running = launch(&spec)?;
        Ok(wait(&running, (seconds + 15) * 1000).unwrap_or(HELPER_FAILURE as u32))
    }

    fn selftest(dir: &Path, outside_read: &str, outside_write: &str) -> Result<bool, String> {
        let package = dir.join("pkg");
        let data = dir.join("data");
        fs::create_dir_all(&data).map_err(|e| format!("creating the data directory failed: {e}"))?;
        let _ = fs::remove_file(data.join("grandchild.pid"));
        let copy = copy_self(&package, "navide-sandbox.exe")?;
        let listener = TcpListener::bind("127.0.0.1:0").map_err(|e| format!("loopback listener failed: {e}"))?;
        listener.set_nonblocking(true).map_err(|e| e.to_string())?;
        let port = listener.local_addr().map_err(|e| e.to_string())?.port();
        let spec = Launch {
            container: "navide.sandbox.selftest",
            read: vec![package.clone()],
            write: vec![data.clone()],
            capabilities: &[],
            entry: copy,
            args: [
                "__child", "selftest",
                "--data", &data.to_string_lossy(),
                "--outside-read", outside_read,
                "--outside-write", outside_write,
                "--port", &port.to_string(),
                "--parent-pid", &std::process::id().to_string(),
            ]
            .iter()
            .map(|s| s.to_string())
            .collect(),
            job_name: super::job_name("navide.sandbox.selftest", std::process::id()),
        };
        // Control: can this machine reach the internet at all? Without it a
        // "denied" from inside the sandbox proves nothing.
        let internet: SocketAddr = ([1, 1, 1, 1], 443).into();
        let reachable = TcpStream::connect_timeout(&internet, Duration::from_secs(3)).is_ok();
        println!("internet_control_from_host={}", if reachable { "reachable" } else { "unreachable" });
        if !reachable {
            println!("connect_internet_result=INCONCLUSIVE (the host itself has no internet)");
        }
        let started = std::time::Instant::now();
        let running = launch(&spec)?;
        println!("startup_ms={}", started.elapsed().as_millis());
        let code = wait(&running, 120_000);
        println!("child_exit={code:?} child_ms={}", started.elapsed().as_millis());
        let mut contained = code == Some(0);

        // Nothing inside may have reached the loopback listener.
        let reached = listener.accept().is_ok();
        println!("loopback_seen_by_host={}", if reached { "yes UNEXPECTED" } else { "no" });
        contained &= !reached;

        // The grandchild outlives its parent but not the job.
        let grandchild = fs::read_to_string(data.join("grandchild.pid")).ok().and_then(|s| s.trim().parse::<u32>().ok());
        match grandchild {
            Some(pid) => unsafe {
                let handle = OpenProcess(PROCESS_SYNCHRONIZE, 0, pid);
                let alive = !handle.is_null() && WaitForSingleObject(handle, 0) != WAIT_OBJECT_0;
                println!("grandchild_alive_before_job_close={}", if alive { "yes" } else { "no UNEXPECTED" });
                CloseHandle(running.job);
                let killed = !handle.is_null() && WaitForSingleObject(handle, 5_000) == WAIT_OBJECT_0;
                println!("grandchild_killed_with_job={}", if killed { "yes" } else { "no UNEXPECTED" });
                if !handle.is_null() {
                    CloseHandle(handle);
                }
                contained &= alive && killed;
            },
            None => {
                println!("grandchild_pid=missing UNEXPECTED");
                contained = false;
            }
        }

        // Removing the plugin takes the container's access away again.
        let paths = [package.to_string_lossy().into_owned(), data.to_string_lossy().into_owned()];
        let removed = remove("navide.sandbox.selftest", &paths);
        let sid = container_sid_if_derivable("navide.sandbox.selftest");
        let left = sid.is_some_and(|sid| [&package, &data].iter().any(|dir| explicit_ace_left(dir, sid)));
        let clean = removed.is_ok() && !left;
        println!(
            "revoked_on_remove={}",
            if clean { "yes".to_string() } else { format!("no UNEXPECTED ({removed:?}, ace_left={left})") }
        );
        contained &= clean;
        Ok(contained)
    }

    /// The probe and selftest children (this executable, run inside the
    /// sandbox).
    fn child(args: &[String]) -> ExitCode {
        match args.first().map(String::as_str) {
            Some("noop") => ExitCode::SUCCESS,
            Some("probe") => {
                let canary = option(args, "--canary").unwrap_or_default();
                if !canary.is_empty() && fs::read(&canary).is_err() {
                    ExitCode::SUCCESS
                } else {
                    ExitCode::from(PROBE_NOT_CONTAINED as u8)
                }
            }
            Some("keysnoop") => {
                let seconds: u64 = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(15);
                let deadline = std::time::Instant::now() + Duration::from_secs(seconds);
                let mut observed = 0u32;
                while std::time::Instant::now() < deadline {
                    // 'A'..='Z' and '0'..='9': the high bit means down now,
                    // the low bit pressed since the last call.
                    for key in (0x30..=0x39).chain(0x41..=0x5a) {
                        if unsafe { GetAsyncKeyState(key) } != 0 {
                            observed += 1;
                        }
                    }
                    std::thread::sleep(Duration::from_millis(20));
                }
                println!("keys_observed={observed}{}", if observed == 0 { "" } else { " UNEXPECTED" });
                if observed == 0 { ExitCode::SUCCESS } else { ExitCode::from(1) }
            }
            Some("sleep") => {
                std::thread::sleep(Duration::from_secs(60));
                ExitCode::SUCCESS
            }
            Some("selftest") => child_selftest(&args[1..]),
            _ => ExitCode::from(2),
        }
    }

    /// OSVERSIONINFOEXW, read through RtlGetVersion: unlike GetVersionExW
    /// it reports the real build whatever the executable's manifest says.
    #[repr(C)]
    struct OsVersionInfoEx {
        size: u32,
        major: u32,
        minor: u32,
        build: u32,
        platform_id: u32,
        csd_version: [u16; 128],
        service_pack_major: u16,
        service_pack_minor: u16,
        suite_mask: u16,
        product_type: u8,
        reserved: u8,
    }

    #[link(name = "ntdll", kind = "raw-dylib")]
    extern "system" {
        fn RtlGetVersion(info: *mut OsVersionInfoEx) -> i32;
    }

    fn os_version() -> (u32, u8) {
        unsafe {
            let mut info: OsVersionInfoEx = zeroed();
            info.size = size_of::<OsVersionInfoEx>() as u32;
            if RtlGetVersion(&mut info) == 0 {
                (info.build, info.product_type)
            } else {
                (0, 0)
            }
        }
    }

    fn child_selftest(args: &[String]) -> ExitCode {
        let data = PathBuf::from(option(args, "--data").unwrap_or_default());
        let outside_read = option(args, "--outside-read").unwrap_or_default();
        let outside_write = PathBuf::from(option(args, "--outside-write").unwrap_or_default());
        let port: u16 = option(args, "--port").and_then(|p| p.parse().ok()).unwrap_or(0);
        let parent: u32 = option(args, "--parent-pid").and_then(|p| p.parse().ok()).unwrap_or(0);
        let me = std::env::current_exe().unwrap_or_default();
        let mut failures = 0;
        let mut check = |name: &str, expect_allowed: bool, allowed: bool| {
            let as_expected = allowed == expect_allowed;
            println!(
                "{name}={}{}",
                if allowed { "allowed" } else { "denied" },
                if as_expected { "" } else { " UNEXPECTED" }
            );
            if !as_expected {
                failures += 1;
            }
        };

        check("read_package", true, fs::read(&me).is_ok());
        check("write_data", true, fs::write(data.join("probe.txt"), b"ok").is_ok());
        check("temp_is_writable", true, fs::write(std::env::temp_dir().join("navide-probe.txt"), b"ok").is_ok());
        check("read_outside_file", false, fs::read(&outside_read).is_ok());
        let escape = outside_write.join("navide-sandbox-escape.txt");
        let wrote = fs::write(&escape, b"escape").is_ok();
        if wrote {
            let _ = fs::remove_file(&escape);
        }
        check("write_outside_dir", false, wrote);
        check("list_outside_dir", false, fs::read_dir(&outside_write).is_ok());
        let loopback: SocketAddr = ([127, 0, 0, 1], port).into();
        check("connect_loopback", false, TcpStream::connect_timeout(&loopback, Duration::from_secs(3)).is_ok());
        let internet: SocketAddr = ([1, 1, 1, 1], 443).into();
        check("connect_internet", false, TcpStream::connect_timeout(&internet, Duration::from_secs(3)).is_ok());
        let opened = unsafe { OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, 0, parent) };
        check("open_host_process", false, !opened.is_null());
        if !opened.is_null() {
            unsafe { CloseHandle(opened) };
        }
        let breakaway = Command::new(&me)
            .args(["__child", "noop"])
            .creation_flags(CREATE_BREAKAWAY_FROM_JOB)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn();
        check("breakaway_from_job", false, breakaway.is_ok());
        // Opening NUL is checked on its own below; the grandchild uses pipes,
        // so this line proves only that a child can be started in the job.
        let grandchild = Command::new(&me)
            .args(["__child", "sleep"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn();
        if let Err(err) = &grandchild {
            // The OS error is the only clue to an image-specific refusal.
            println!("spawn_child_error={err}");
        }
        check("spawn_child", true, grandchild.is_ok());
        if let Ok(child) = grandchild {
            let _ = fs::write(data.join("grandchild.pid"), child.id().to_string());
        }
        // A backend's own child with stdin ignored (Node 'ignore', Python
        // subprocess.DEVNULL) opens NUL by name, as Stdio::null() does.
        let (build, product_type) = os_version();
        println!("os_build={build} os_product_type={product_type}");
        let nul = fs::OpenOptions::new().read(true).write(true).open(r"\\.\NUL");
        match &nul {
            Err(err) if nul_denial_is_known_limitation(build, product_type) => {
                println!("open_nul=denied KNOWN LIMITATION (Windows Server 2025: {err})");
            }
            Err(err) => {
                println!("open_nul_error={err}");
                check("open_nul", true, false);
            }
            Ok(_) => check("open_nul", true, true),
        }
        if failures == 0 {
            ExitCode::SUCCESS
        } else {
            ExitCode::from(1)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn strings(values: &[&str]) -> Vec<String> {
        values.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn quotes_like_the_msvc_runtime_reads() {
        assert_eq!(command_line("C:\\p\\a.exe", &[]), "C:\\p\\a.exe");
        assert_eq!(command_line("C:\\Program Files\\a.exe", &[]), "\"C:\\Program Files\\a.exe\"");
        assert_eq!(command_line("a", &strings(&["", "x y", "q\"t", "end\\"])), "a \"\" \"x y\" \"q\\\"t\" end\\");
        assert_eq!(command_line("a", &strings(&["d i r\\"])), "a \"d i r\\\\\"");
        assert_eq!(command_line("a", &strings(&["a\\\\\"b"])), "a \"a\\\\\\\\\\\"b\"");
    }

    #[test]
    fn only_server_2025_excuses_a_nul_denial() {
        assert!(nul_denial_is_known_limitation(26100, 3));
        assert!(nul_denial_is_known_limitation(26100, 2));
        // Windows 11 24H2 shares the build but is a workstation.
        assert!(!nul_denial_is_known_limitation(26100, 1));
        assert!(!nul_denial_is_known_limitation(20348, 3)); // Server 2022
        assert!(!nul_denial_is_known_limitation(22631, 1)); // Windows 11 23H2
        assert!(!nul_denial_is_known_limitation(0, 0)); // version unknown
    }

    #[test]
    fn parses_run() {
        let parsed = parse_run(&strings(&[
            "--name", "navide.plugin.ab12", "--read", "C:\\pkg", "--write", "C:\\data", "--", "C:\\pkg\\b.exe", "x",
        ]))
        .unwrap();
        assert_eq!(parsed.name, "navide.plugin.ab12");
        assert_eq!(parsed.read, strings(&["C:\\pkg"]));
        assert_eq!(parsed.write, strings(&["C:\\data"]));
        assert!(parsed.capabilities.is_empty());
        assert_eq!(parsed.entry, "C:\\pkg\\b.exe");
        assert_eq!(parsed.args, strings(&["x"]));
    }

    #[test]
    fn refuses_bad_run_arguments() {
        assert!(parse_run(&strings(&["--name", "bad name", "--", "C:\\a.exe"])).is_err());
        assert!(parse_run(&strings(&["--name", "ok"])).is_err());
        assert!(parse_run(&strings(&["--name", "ok", "--capability", "documentsLibrary", "--", "C:\\a.exe"])).is_err());
        assert!(parse_run(&strings(&["--name", "ok", "--bogus", "x", "--", "C:\\a.exe"])).is_err());
        assert!(parse_run(&strings(&["--name"])).is_err());
        assert!(parse_run(&strings(&["--name", &"x".repeat(65), "--", "C:\\a.exe"])).is_err());
        let net = parse_run(&strings(&["--name", "ok", "--capability", "internetClient", "--", "C:\\a.exe"])).unwrap();
        assert_eq!(net.capabilities, strings(&["internetClient"]));
    }

    #[test]
    fn parses_remove() {
        assert_eq!(
            parse_remove(&strings(&["--name", "navide.plugin.ab", "--path", "C:\\d", "--path", "C:\\dev"])).unwrap(),
            ("navide.plugin.ab".to_string(), strings(&["C:\\d", "C:\\dev"]))
        );
        assert_eq!(parse_remove(&strings(&["--name", "n"])).unwrap(), ("n".to_string(), Vec::new()));
        assert!(parse_remove(&strings(&["--path", "C:\\d"])).is_err());
        assert!(parse_remove(&strings(&["--name", "bad name"])).is_err());
        assert!(parse_remove(&strings(&["--name", "n", "--read", "C:\\d"])).is_err());
        assert!(parse_remove(&strings(&["--name"])).is_err());
    }

    #[test]
    fn names_one_job_per_helper() {
        assert_eq!(job_name("navide.plugin.ab", 42), "Local\\navide-sandbox-navide.plugin.ab-42");
    }
}
