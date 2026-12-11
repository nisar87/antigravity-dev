using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

namespace AgyGuard
{
    internal static class Program
    {
        private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;
        private const int JobObjectBasicAccountingInformation = 1;
        private const int JobObjectExtendedLimitInformation = 9;
        private const uint MOVEFILE_REPLACE_EXISTING = 0x00000001;
        private const uint MOVEFILE_WRITE_THROUGH = 0x00000008;

        private const uint CREATE_SUSPENDED = 0x00000004;
        private const uint CREATE_UNICODE_ENVIRONMENT = 0x00000400;

        private const uint WAIT_OBJECT_0 = 0x00000000;
        private const uint WAIT_TIMEOUT = 0x00000102;
        private const uint INFINITE = 0xFFFFFFFF;

        private const uint TOKEN_ASSIGN_PRIMARY = 0x0001;
        private const uint TOKEN_DUPLICATE = 0x0002;
        private const uint TOKEN_QUERY = 0x0008;
        private const uint TOKEN_ADJUST_DEFAULT = 0x0080;
        private const uint MAXIMUM_ALLOWED = 0x02000000;

        private const int SecurityImpersonation = 2;
        private const int TokenPrimary = 1;
        private const int TokenIntegrityLevel = 25;
        private const uint SE_GROUP_INTEGRITY = 0x00000020;

        private const string WorkspaceMutexPrefix = @"Local\AgyGuard-";
        private const string ParallelSemaphoreName = @"Local\AgyGuardParallel";
        private const int DefaultMaxParallel = 1;
        private const int MaxParallelCap = 4;
        private const int DefaultMaxSeconds = 3900;

        private static readonly HashSet<string> AllowedEnvVars = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "SYSTEMROOT",
            "SYSTEMDRIVE",
            "WINDIR",
            "COMSPEC",
            "PATH",
            "PATHEXT",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "USERNAME",
            "USERDOMAIN",
            "HOMEDRIVE",
            "HOMEPATH",
            "APPDATA",
            "LOCALAPPDATA",
            "PROGRAMDATA",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "PROGRAMW6432",
            "COMMONPROGRAMFILES",
            "COMMONPROGRAMFILES(X86)",
            "COMMONPROGRAMW6432",
            "PUBLIC",
            "ALLUSERSPROFILE",
            "COMPUTERNAME",
            "OS",
            "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE",
            "PROCESSOR_IDENTIFIER",
            "PROCESSOR_LEVEL",
            "PROCESSOR_REVISION",
            "LANG",
            "LC_ALL",
            "TZ",
            "TERM",
            "NO_COLOR",
            "PYTHONUTF8",
            "PYTHONIOENCODING"
        };

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        {
            public long TotalUserTime;
            public long TotalKernelTime;
            public long ThisPeriodTotalUserTime;
            public long ThisPeriodTotalKernelTime;
            public uint TotalPageFaultCount;
            public uint TotalProcesses;
            public uint ActiveProcesses;
            public uint TotalTerminatedProcesses;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct IO_COUNTERS
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct STARTUPINFO
        {
            public int cb;
            public string lpReserved;
            public string lpDesktop;
            public string lpTitle;
            public int dwX;
            public int dwY;
            public int dwXSize;
            public int dwYSize;
            public int dwXCountChars;
            public int dwYCountChars;
            public int dwFillAttribute;
            public int dwFlags;
            public short wShowWindow;
            public short cbReserved2;
            public IntPtr lpReserved2;
            public IntPtr hStdInput;
            public IntPtr hStdOutput;
            public IntPtr hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct PROCESS_INFORMATION
        {
            public IntPtr hProcess;
            public IntPtr hThread;
            public int dwProcessId;
            public int dwThreadId;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct SID_AND_ATTRIBUTES
        {
            public IntPtr Sid;
            public uint Attributes;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct TOKEN_MANDATORY_LABEL
        {
            public SID_AND_ATTRIBUTES Label;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr GetCommandLineW();

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateJobObjectW(IntPtr lpJobAttributes, string lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool SetInformationJobObject(
            IntPtr hJob,
            int JobObjectInfoClass,
            ref JOBOBJECT_EXTENDED_LIMIT_INFORMATION lpJobObjectInfo,
            uint cbJobObjectInfoLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool QueryInformationJobObject(
            IntPtr hJob,
            int JobObjectInfoClass,
            out JOBOBJECT_BASIC_ACCOUNTING_INFORMATION lpJobObjectInfo,
            uint cbJobObjectInfoLength,
            out uint lpReturnLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool TerminateJobObject(IntPtr hJob, uint uExitCode);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool MoveFileExW(
            string lpExistingFileName,
            string lpNewFileName,
            uint dwFlags);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CreateProcessW(
            string lpApplicationName,
            StringBuilder lpCommandLine,
            IntPtr lpProcessAttributes,
            IntPtr lpThreadAttributes,
            [MarshalAs(UnmanagedType.Bool)] bool bInheritHandles,
            uint dwCreationFlags,
            IntPtr lpEnvironment,
            string lpCurrentDirectory,
            ref STARTUPINFO lpStartupInfo,
            out PROCESS_INFORMATION lpProcessInformation);

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CreateProcessAsUserW(
            IntPtr hToken,
            string lpApplicationName,
            StringBuilder lpCommandLine,
            IntPtr lpProcessAttributes,
            IntPtr lpThreadAttributes,
            [MarshalAs(UnmanagedType.Bool)] bool bInheritHandles,
            uint dwCreationFlags,
            IntPtr lpEnvironment,
            string lpCurrentDirectory,
            ref STARTUPINFO lpStartupInfo,
            out PROCESS_INFORMATION lpProcessInformation);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint ResumeThread(IntPtr hThread);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint WaitForSingleObject(IntPtr hHandle, uint dwMilliseconds);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetExitCodeProcess(IntPtr hProcess, out uint lpExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool TerminateProcess(IntPtr hProcess, uint uExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CloseHandle(IntPtr hObject);

        [DllImport("kernel32.dll")]
        private static extern IntPtr GetCurrentProcess();

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr LocalFree(IntPtr hMem);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool OpenProcessToken(IntPtr ProcessHandle, uint DesiredAccess, out IntPtr TokenHandle);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool DuplicateTokenEx(
            IntPtr hExistingToken,
            uint dwDesiredAccess,
            IntPtr lpTokenAttributes,
            int ImpersonationLevel,
            int TokenType,
            out IntPtr phNewToken);

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool ConvertStringSidToSidW(string StringSid, out IntPtr Sid);

        [DllImport("advapi32.dll")]
        private static extern int GetLengthSid(IntPtr pSid);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool SetTokenInformation(
            IntPtr TokenHandle,
            int TokenInformationClass,
            ref TOKEN_MANDATORY_LABEL TokenInformation,
            uint TokenInformationLength);

        private static int Main(string[] args)
        {
            bool needsLock = HasPrintToken(args);
            Mutex singleRunMutex = null;
            bool mutexOwned = false;
            Semaphore parallelSemaphore = null;
            bool semaphoreOwned = false;

            IntPtr hJob = IntPtr.Zero;
            IntPtr hLowToken = IntPtr.Zero;
            IntPtr lpEnv = IntPtr.Zero;
            PROCESS_INFORMATION pi = new PROCESS_INFORMATION();

            try
            {
                if (needsLock)
                {
                    bool createdNew;
                    singleRunMutex = new Mutex(false, GetWorkspaceMutexName(), out createdNew);
                    try
                    {
                        mutexOwned = singleRunMutex.WaitOne(0, false);
                    }
                    catch (AbandonedMutexException)
                    {
                        mutexOwned = true;
                    }

                    if (!mutexOwned)
                    {
                        Console.Error.WriteLine("agy-guard: another agy dispatch is already running");
                        return 75;
                    }

                    int maxParallel = GetMaxParallel();
                    bool semCreated;
                    parallelSemaphore = new Semaphore(maxParallel, maxParallel, GetParallelSemaphoreName(), out semCreated);
                    try
                    {
                        semaphoreOwned = parallelSemaphore.WaitOne(0, false);
                    }
                    catch (AbandonedMutexException)
                    {
                        semaphoreOwned = true;
                    }
                    if (!semaphoreOwned)
                    {
                        Console.Error.WriteLine("agy-guard: another agy dispatch is already running (parallel limit reached)");
                        return 75;
                    }
                }

                string realTarget = GetRealTarget();
                string rawCmdLine = Marshal.PtrToStringUni(GetCommandLineW()) ?? string.Empty;
                string strippedArgs = StripFirstToken(rawCmdLine);

                StringBuilder childCmdLine = new StringBuilder();
                childCmdLine.Append('"').Append(realTarget).Append('"');
                string targetPrefix = Environment.GetEnvironmentVariable("AGY_GUARD_TARGET_PREFIX");
                if (!string.IsNullOrEmpty(targetPrefix) && targetPrefix.Trim().Length > 0)
                {
                    childCmdLine.Append(' ').Append(targetPrefix.Trim());
                }
                if (strippedArgs.Length > 0)
                {
                    if (strippedArgs[0] != ' ' && strippedArgs[0] != '\t')
                    {
                        childCmdLine.Append(' ');
                    }
                    childCmdLine.Append(strippedArgs);
                }
                if (needsLock &&
                    string.Equals(Environment.GetEnvironmentVariable("AGY_GUARD_FORCE_JSON"), "1", StringComparison.Ordinal) &&
                    !HasOutputFormatToken(args))
                {
                    childCmdLine.Append(" --output-format json");
                }

                string envMode = Environment.GetEnvironmentVariable("AGY_GUARD_ENV_MODE");
                bool inheritEnv = string.Equals(envMode, "inherit", StringComparison.OrdinalIgnoreCase);
                lpEnv = inheritEnv ? BuildInheritedEnvironmentBlock() : BuildScrubbedEnvironmentBlock();

                bool useLowIntegrity = string.Equals(
                    Environment.GetEnvironmentVariable("AGY_GUARD_INTEGRITY"),
                    "low",
                    StringComparison.OrdinalIgnoreCase);

                hJob = CreateJobObjectW(IntPtr.Zero, null);
                if (hJob == IntPtr.Zero)
                {
                    Console.Error.WriteLine("agy-guard: CreateJobObject failed (" + Marshal.GetLastWin32Error() + ")");
                    return 1;
                }

                JOBOBJECT_EXTENDED_LIMIT_INFORMATION jobInfo = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
                jobInfo.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                int infoSize = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
                if (!SetInformationJobObject(hJob, JobObjectExtendedLimitInformation, ref jobInfo, (uint)infoSize))
                {
                    Console.Error.WriteLine("agy-guard: SetInformationJobObject failed (" + Marshal.GetLastWin32Error() + ")");
                    return 1;
                }

                STARTUPINFO si = new STARTUPINFO();
                si.cb = Marshal.SizeOf(typeof(STARTUPINFO));

                uint creationFlags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT;
                string appName = (realTarget.IndexOf('\\') >= 0 || realTarget.IndexOf('/') >= 0) ? realTarget : null;

                bool created;
                if (useLowIntegrity)
                {
                    hLowToken = CreateLowIntegrityPrimaryToken();
                    if (hLowToken == IntPtr.Zero)
                    {
                        return 1;
                    }
                    created = CreateProcessAsUserW(
                        hLowToken,
                        appName,
                        childCmdLine,
                        IntPtr.Zero,
                        IntPtr.Zero,
                        true,
                        creationFlags,
                        lpEnv,
                        null,
                        ref si,
                        out pi);
                }
                else
                {
                    created = CreateProcessW(
                        appName,
                        childCmdLine,
                        IntPtr.Zero,
                        IntPtr.Zero,
                        true,
                        creationFlags,
                        lpEnv,
                        null,
                        ref si,
                        out pi);
                }

                if (!created)
                {
                    Console.Error.WriteLine("agy-guard: failed to launch target '" + realTarget + "' (win32=" + Marshal.GetLastWin32Error() + ")");
                    return 1;
                }

                if (!AssignProcessToJobObject(hJob, pi.hProcess))
                {
                    int err = Marshal.GetLastWin32Error();
                    TerminateProcess(pi.hProcess, 1);
                    Console.Error.WriteLine("agy-guard: AssignProcessToJobObject failed (" + err + ")");
                    return 1;
                }

                int guardPid = Process.GetCurrentProcess().Id;
                string stateFilePath = GetStateFilePath(guardPid);
                string startedUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
                string argsPreview = BuildArgsPreview(strippedArgs);
                string integrityLabel = useLowIntegrity ? "low" : "default";
                string cwd = Environment.CurrentDirectory;
                string runIdHint = GetEnvTrimmed("AGY_GUARD_RUN_ID");
                if (string.IsNullOrEmpty(runIdHint))
                {
                    runIdHint = GetEnvTrimmed("AGENT_MCP_RUN_ID");
                }
                string wrapperHint = GetEnvTrimmed("AGY_GUARD_WRAPPER");

                WriteStateFile(stateFilePath, guardPid, pi.dwProcessId, cwd, startedUtc, null, argsPreview, integrityLabel, "running", null, runIdHint, wrapperHint);

                if (ResumeThread(pi.hThread) == unchecked((uint)-1))
                {
                    int err = Marshal.GetLastWin32Error();
                    TerminateJobObject(hJob, 1);
                    WaitForJobEmpty(hJob, 5000);
                    string endedUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
                    WriteStateFile(stateFilePath, guardPid, pi.dwProcessId, cwd, startedUtc, endedUtc, argsPreview, integrityLabel, "exited", 1, runIdHint, wrapperHint);
                    Console.Error.WriteLine("agy-guard: ResumeThread failed (" + err + ")");
                    return 1;
                }

                CloseHandle(pi.hThread);
                pi.hThread = IntPtr.Zero;

                int maxSeconds = GetMaxSeconds();
                Stopwatch wallClock = Stopwatch.StartNew();
                uint waitResult = WaitProcessWithTimeout(pi.hProcess, maxSeconds);

                if (waitResult == WAIT_TIMEOUT)
                {
                    TerminateJobObject(hJob, 124);
                    WaitForSingleObject(pi.hProcess, 5000);
                    WaitForJobEmpty(hJob, 5000);
                    string endedUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
                    WriteStateFile(stateFilePath, guardPid, pi.dwProcessId, cwd, startedUtc, endedUtc, argsPreview, integrityLabel, "exited", 124, runIdHint, wrapperHint);
                    Console.Error.WriteLine("agy-guard: wall-clock limit reached, process tree terminated");
                    return 124;
                }

                if (waitResult != WAIT_OBJECT_0)
                {
                    int err = Marshal.GetLastWin32Error();
                    TerminateJobObject(hJob, 1);
                    WaitForJobEmpty(hJob, 5000);
                    string endedUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
                    WriteStateFile(stateFilePath, guardPid, pi.dwProcessId, cwd, startedUtc, endedUtc, argsPreview, integrityLabel, "exited", 1, runIdHint, wrapperHint);
                    Console.Error.WriteLine("agy-guard: WaitForSingleObject failed (" + err + ")");
                    return 1;
                }

                long remainingMs = Math.Max(0L, (long)maxSeconds * 1000L - wallClock.ElapsedMilliseconds);
                if (!WaitForJobEmpty(hJob, remainingMs))
                {
                    TerminateJobObject(hJob, 124);
                    WaitForJobEmpty(hJob, 5000);
                    string endedUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
                    WriteStateFile(stateFilePath, guardPid, pi.dwProcessId, cwd, startedUtc, endedUtc, argsPreview, integrityLabel, "exited", 124, runIdHint, wrapperHint);
                    Console.Error.WriteLine("agy-guard: wall-clock limit reached waiting for job processes, process tree terminated");
                    return 124;
                }

                uint rawExitCode;
                if (!GetExitCodeProcess(pi.hProcess, out rawExitCode))
                {
                    rawExitCode = 1;
                }
                int exitCode = unchecked((int)rawExitCode);
                string normalEndedUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
                WriteStateFile(stateFilePath, guardPid, pi.dwProcessId, cwd, startedUtc, normalEndedUtc, argsPreview, integrityLabel, "exited", exitCode, runIdHint, wrapperHint);
                return exitCode;
            }
            finally
            {
                if (pi.hThread != IntPtr.Zero)
                {
                    CloseHandle(pi.hThread);
                }
                if (pi.hProcess != IntPtr.Zero)
                {
                    CloseHandle(pi.hProcess);
                }
                if (hJob != IntPtr.Zero)
                {
                    CloseHandle(hJob);
                }
                if (hLowToken != IntPtr.Zero)
                {
                    CloseHandle(hLowToken);
                }
                if (lpEnv != IntPtr.Zero)
                {
                    Marshal.FreeHGlobal(lpEnv);
                }
                if (parallelSemaphore != null)
                {
                    if (semaphoreOwned)
                    {
                        try
                        {
                            parallelSemaphore.Release();
                        }
                        catch (SemaphoreFullException)
                        {
                        }
                    }
                    parallelSemaphore.Dispose();
                }
                if (singleRunMutex != null)
                {
                    if (mutexOwned)
                    {
                        try
                        {
                            singleRunMutex.ReleaseMutex();
                        }
                        catch (ApplicationException)
                        {
                        }
                    }
                    singleRunMutex.Dispose();
                }
            }
        }

        // Workspace key: first 16 hex chars of SHA-256 over the lower-cased full current directory
        // (trailing separators trimmed). agyctl.workspace_key() computes the same value.
        internal static string GetWorkspaceKey(string dir)
        {
            string full = Path.GetFullPath(dir);
            if (full.Length > 3)
            {
                full = full.TrimEnd('\\', '/');
            }
            byte[] hash;
            using (SHA256 sha = SHA256.Create())
            {
                hash = sha.ComputeHash(Encoding.UTF8.GetBytes(full.ToLowerInvariant()));
            }
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < 8; i++)
            {
                sb.Append(hash[i].ToString("x2"));
            }
            return sb.ToString();
        }

        private static string GetLockNamespace()
        {
            string ns = Environment.GetEnvironmentVariable("AGY_GUARD_LOCK_NAMESPACE");
            if (string.IsNullOrEmpty(ns))
            {
                return string.Empty;
            }
            ns = ns.Trim().Replace("\\", "_").Replace("/", "_");
            return ns;
        }

        private static string GetWorkspaceMutexName()
        {
            string ns = GetLockNamespace();
            string key = GetWorkspaceKey(Environment.CurrentDirectory);
            if (string.IsNullOrEmpty(ns))
            {
                return WorkspaceMutexPrefix + key;
            }
            return @"Local\" + ns + "-AgyGuard-" + key;
        }

        private static string GetParallelSemaphoreName()
        {
            string ns = GetLockNamespace();
            if (string.IsNullOrEmpty(ns))
            {
                return ParallelSemaphoreName;
            }
            return @"Local\" + ns + "-AgyGuardParallel";
        }

        private static string GetEnvTrimmed(string name)
        {
            string val = Environment.GetEnvironmentVariable(name);
            return string.IsNullOrEmpty(val) ? null : val.Trim();
        }

        private static bool WaitForJobEmpty(IntPtr hJob, long timeoutMs)
        {
            if (hJob == IntPtr.Zero)
            {
                return true;
            }
            Stopwatch sw = Stopwatch.StartNew();
            uint infoSize = (uint)Marshal.SizeOf(typeof(JOBOBJECT_BASIC_ACCOUNTING_INFORMATION));
            while (true)
            {
                JOBOBJECT_BASIC_ACCOUNTING_INFORMATION acct;
                uint retLen;
                if (!QueryInformationJobObject(hJob, JobObjectBasicAccountingInformation, out acct, infoSize, out retLen))
                {
                    return true;
                }
                if (acct.ActiveProcesses == 0)
                {
                    return true;
                }
                if (sw.ElapsedMilliseconds >= timeoutMs)
                {
                    return false;
                }
                Thread.Sleep(25);
            }
        }

        private static int GetMaxParallel()
        {
            string raw = Environment.GetEnvironmentVariable("AGY_GUARD_MAX_PARALLEL");
            int parsed;
            if (string.IsNullOrEmpty(raw) || !int.TryParse(raw.Trim(), out parsed))
            {
                return DefaultMaxParallel;
            }
            if (parsed < 1)
            {
                return 1;
            }
            if (parsed > MaxParallelCap)
            {
                return MaxParallelCap;
            }
            return parsed;
        }

        private static bool HasPrintToken(string[] args)
        {
            if (args == null)
            {
                return false;
            }
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--print", StringComparison.Ordinal))
                {
                    return true;
                }
            }
            return false;
        }

        private static bool HasOutputFormatToken(string[] args)
        {
            if (args == null)
            {
                return false;
            }
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--output-format", StringComparison.Ordinal) ||
                    args[i].StartsWith("--output-format=", StringComparison.Ordinal))
                {
                    return true;
                }
            }
            return false;
        }

        private static string GetRealTarget()
        {
            string overridePath = Environment.GetEnvironmentVariable("AGY_GUARD_REAL_AGY");
            if (!string.IsNullOrEmpty(overridePath))
            {
                string trimmed = overridePath.Trim();
                if (trimmed.Length > 0)
                {
                    return trimmed;
                }
            }
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(Path.Combine(Path.Combine(localAppData, "agy"), "bin"), "agy.exe");
        }

        private static string StripFirstToken(string cmdLine)
        {
            if (string.IsNullOrEmpty(cmdLine))
            {
                return string.Empty;
            }
            int i = 0;
            int len = cmdLine.Length;
            while (i < len && (cmdLine[i] == ' ' || cmdLine[i] == '\t'))
            {
                i++;
            }
            bool inQuotes = false;
            while (i < len)
            {
                char c = cmdLine[i];
                if (c == '"')
                {
                    inQuotes = !inQuotes;
                }
                else if (!inQuotes && (c == ' ' || c == '\t' || c == '\r' || c == '\n'))
                {
                    break;
                }
                i++;
            }
            return cmdLine.Substring(i);
        }

        private static IntPtr BuildScrubbedEnvironmentBlock()
        {
            List<string> exactExtra = new List<string>();
            List<string> prefixExtra = new List<string>();

            string allowRaw = Environment.GetEnvironmentVariable("AGY_GUARD_ENV_ALLOW");
            if (!string.IsNullOrEmpty(allowRaw))
            {
                string[] parts = allowRaw.Split(',');
                for (int i = 0; i < parts.Length; i++)
                {
                    string entry = parts[i].Trim();
                    if (entry.Length == 0)
                    {
                        continue;
                    }
                    if (entry.EndsWith("*", StringComparison.Ordinal))
                    {
                        prefixExtra.Add(entry.Substring(0, entry.Length - 1));
                    }
                    else
                    {
                        exactExtra.Add(entry);
                    }
                }
            }

            SortedDictionary<string, string> filtered = new SortedDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            IDictionary envVars = Environment.GetEnvironmentVariables();
            foreach (DictionaryEntry de in envVars)
            {
                string key = de.Key as string;
                string val = de.Value as string;
                if (string.IsNullOrEmpty(key) || val == null)
                {
                    continue;
                }
                if (IsEnvAllowed(key, exactExtra, prefixExtra))
                {
                    filtered[key] = val;
                }
            }

            filtered["AGY_GUARD_ACTIVE"] = "1";
            return ToEnvironmentBlock(filtered);
        }

        private static IntPtr BuildInheritedEnvironmentBlock()
        {
            SortedDictionary<string, string> all = new SortedDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (DictionaryEntry de in Environment.GetEnvironmentVariables())
            {
                string key = de.Key as string;
                string val = de.Value as string;
                if (!string.IsNullOrEmpty(key) && val != null)
                {
                    all[key] = val;
                }
            }
            all["AGY_GUARD_ACTIVE"] = "1";
            return ToEnvironmentBlock(all);
        }

        private static IntPtr ToEnvironmentBlock(SortedDictionary<string, string> vars)
        {
            StringBuilder sb = new StringBuilder();
            foreach (KeyValuePair<string, string> kv in vars)
            {
                sb.Append(kv.Key).Append('=').Append(kv.Value).Append('\0');
            }
            sb.Append('\0');
            byte[] bytes = Encoding.Unicode.GetBytes(sb.ToString());
            IntPtr ptr = Marshal.AllocHGlobal(bytes.Length);
            Marshal.Copy(bytes, 0, ptr, bytes.Length);
            return ptr;
        }

        private static bool IsEnvAllowed(string name, List<string> exactExtra, List<string> prefixExtra)
        {
            if (AllowedEnvVars.Contains(name))
            {
                return true;
            }
            for (int i = 0; i < exactExtra.Count; i++)
            {
                if (string.Equals(name, exactExtra[i], StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
            }
            for (int i = 0; i < prefixExtra.Count; i++)
            {
                if (name.StartsWith(prefixExtra[i], StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
            }
            return false;
        }

        private static IntPtr CreateLowIntegrityPrimaryToken()
        {
            IntPtr hToken = IntPtr.Zero;
            IntPtr hNewToken = IntPtr.Zero;
            IntPtr pIntegritySid = IntPtr.Zero;

            try
            {
                if (!OpenProcessToken(
                    GetCurrentProcess(),
                    TOKEN_DUPLICATE | TOKEN_ADJUST_DEFAULT | TOKEN_QUERY | TOKEN_ASSIGN_PRIMARY,
                    out hToken))
                {
                    Console.Error.WriteLine("agy-guard: OpenProcessToken failed (" + Marshal.GetLastWin32Error() + ")");
                    return IntPtr.Zero;
                }

                if (!DuplicateTokenEx(
                    hToken,
                    MAXIMUM_ALLOWED,
                    IntPtr.Zero,
                    SecurityImpersonation,
                    TokenPrimary,
                    out hNewToken))
                {
                    Console.Error.WriteLine("agy-guard: DuplicateTokenEx failed (" + Marshal.GetLastWin32Error() + ")");
                    return IntPtr.Zero;
                }

                if (!ConvertStringSidToSidW("S-1-16-4096", out pIntegritySid))
                {
                    Console.Error.WriteLine("agy-guard: ConvertStringSidToSidW failed (" + Marshal.GetLastWin32Error() + ")");
                    CloseHandle(hNewToken);
                    return IntPtr.Zero;
                }

                TOKEN_MANDATORY_LABEL tml = new TOKEN_MANDATORY_LABEL();
                tml.Label.Attributes = SE_GROUP_INTEGRITY;
                tml.Label.Sid = pIntegritySid;

                uint size = (uint)(Marshal.SizeOf(typeof(TOKEN_MANDATORY_LABEL)) + GetLengthSid(pIntegritySid));
                if (!SetTokenInformation(hNewToken, TokenIntegrityLevel, ref tml, size))
                {
                    Console.Error.WriteLine("agy-guard: SetTokenInformation failed (" + Marshal.GetLastWin32Error() + ")");
                    CloseHandle(hNewToken);
                    return IntPtr.Zero;
                }

                IntPtr result = hNewToken;
                hNewToken = IntPtr.Zero;
                return result;
            }
            finally
            {
                if (pIntegritySid != IntPtr.Zero)
                {
                    LocalFree(pIntegritySid);
                }
                if (hToken != IntPtr.Zero)
                {
                    CloseHandle(hToken);
                }
                if (hNewToken != IntPtr.Zero)
                {
                    CloseHandle(hNewToken);
                }
            }
        }

        private static int GetMaxSeconds()
        {
            string raw = Environment.GetEnvironmentVariable("AGY_GUARD_MAX_SECONDS");
            if (string.IsNullOrEmpty(raw))
            {
                return DefaultMaxSeconds;
            }
            int parsed;
            if (int.TryParse(raw.Trim(), out parsed) && parsed > 0)
            {
                return parsed;
            }
            return DefaultMaxSeconds;
        }

        private static uint WaitProcessWithTimeout(IntPtr hProcess, int maxSeconds)
        {
            long remainingMs = (long)maxSeconds * 1000L;
            while (remainingMs > 0)
            {
                uint chunk = remainingMs > int.MaxValue ? (uint)int.MaxValue : (uint)remainingMs;
                uint res = WaitForSingleObject(hProcess, chunk);
                if (res != WAIT_TIMEOUT)
                {
                    return res;
                }
                remainingMs -= chunk;
            }
            return WAIT_TIMEOUT;
        }

        private static string GetStateFilePath(int guardPid)
        {
            // Named mutex (Local\AgyGuard-*) is kernel-global per session and unaffected by MSIX virtualization.
            // Default state dir uses %USERPROFILE%\.antigravity-dev\guard-runs (not virtualized by MSIX, unlike %LOCALAPPDATA%).
            // Migration note: old state under %LOCALAPPDATA%\agy-guard is ignored.
            string stateDir = Environment.GetEnvironmentVariable("AGY_GUARD_STATE_DIR");
            if (string.IsNullOrEmpty(stateDir) || stateDir.Trim().Length == 0)
            {
                string userProfile = Environment.GetEnvironmentVariable("USERPROFILE");
                if (string.IsNullOrEmpty(userProfile) || userProfile.Trim().Length == 0)
                {
                    userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                }
                stateDir = Path.Combine(Path.Combine(userProfile, ".antigravity-dev"), "guard-runs");
            }
            else
            {
                stateDir = stateDir.Trim();
            }
            Directory.CreateDirectory(stateDir);
            return Path.Combine(stateDir, guardPid + ".json");
        }

        private static string BuildArgsPreview(string strippedArgs)
        {
            string trimmed = strippedArgs.TrimStart(' ', '\t');
            if (trimmed.Length <= 200)
            {
                return trimmed;
            }
            return trimmed.Substring(0, 200);
        }

        private static void WriteStateFile(
            string path,
            int guardPid,
            int childPid,
            string cwd,
            string startedUtc,
            string endedUtc,
            string argsPreview,
            string integrity,
            string state,
            int? exitCode,
            string runIdHint,
            string wrapperHint)
        {
            try
            {
                StringBuilder sb = new StringBuilder();
                sb.Append("{\n");
                sb.Append("  \"guard_pid\": ").Append(guardPid).Append(",\n");
                sb.Append("  \"child_pid\": ").Append(childPid).Append(",\n");
                sb.Append("  \"cwd\": \"").Append(JsonEscape(cwd)).Append("\",\n");
                sb.Append("  \"started_utc\": \"").Append(JsonEscape(startedUtc)).Append("\",\n");
                sb.Append("  \"ended_utc\": ").Append(endedUtc != null ? "\"" + JsonEscape(endedUtc) + "\"" : "null").Append(",\n");
                sb.Append("  \"args_preview\": \"").Append(JsonEscape(argsPreview)).Append("\",\n");
                sb.Append("  \"integrity\": \"").Append(JsonEscape(integrity)).Append("\",\n");
                sb.Append("  \"state\": \"").Append(JsonEscape(state)).Append("\",\n");
                sb.Append("  \"exit_code\": ").Append(exitCode.HasValue ? exitCode.Value.ToString() : "null").Append(",\n");
                sb.Append("  \"run_id\": ").Append(!string.IsNullOrEmpty(runIdHint) ? "\"" + JsonEscape(runIdHint) + "\"" : "null").Append(",\n");
                sb.Append("  \"wrapper\": ").Append(!string.IsNullOrEmpty(wrapperHint) ? "\"" + JsonEscape(wrapperHint) + "\"" : "null").Append("\n");
                sb.Append("}\n");

                string tmpPath = path + ".tmp." + guardPid;
                File.WriteAllText(tmpPath, sb.ToString(), new UTF8Encoding(false));
                if (!MoveFileExW(tmpPath, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
                {
                    File.Copy(tmpPath, path, true);
                    File.Delete(tmpPath);
                }
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("agy-guard: warning: failed to write state file: " + ex.Message);
            }
        }

        private static string JsonEscape(string value)
        {
            if (string.IsNullOrEmpty(value))
            {
                return string.Empty;
            }
            StringBuilder sb = new StringBuilder(value.Length + 8);
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                switch (c)
                {
                    case '\\':
                        sb.Append("\\\\");
                        break;
                    case '"':
                        sb.Append("\\\"");
                        break;
                    case '\b':
                        sb.Append("\\b");
                        break;
                    case '\f':
                        sb.Append("\\f");
                        break;
                    case '\n':
                        sb.Append("\\n");
                        break;
                    case '\r':
                        sb.Append("\\r");
                        break;
                    case '\t':
                        sb.Append("\\t");
                        break;
                    default:
                        if (c < 0x20)
                        {
                            sb.Append("\\u").Append(((int)c).ToString("x4"));
                        }
                        else
                        {
                            sb.Append(c);
                        }
                        break;
                }
            }
            return sb.ToString();
        }
    }
}
