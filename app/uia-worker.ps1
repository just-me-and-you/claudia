# Persistent Windows UI Automation Worker for Official Claude Desktop
# Communicates via line-delimited UTF-8 JSON on stdin/stdout.
# Zero external dependencies (uses built-in Windows .NET UIAutomationClient).

$ErrorActionPreference = 'SilentlyContinue'
[Console]::InputEncoding  = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Web.Extensions

$csharp = @"
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Automation;
using System.Windows.Automation.Text;

public class ClaudeUiaWorker
{
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    public struct MONITORINFO
    {
        public int cbSize;
        public RECT rcMonitor;
        public RECT rcWork;
        public uint dwFlags;
    }

    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr hWnd, uint dwFlags);
    [DllImport("user32.dll")] public static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFO lpmi);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumWindowsProc cb, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Auto)] public static extern int GetClassName(IntPtr hWnd, StringBuilder sb, int max);
    [DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam, uint flags, uint timeout, out IntPtr result);
    [DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
    [DllImport("shcore.dll")] public static extern int SetProcessDpiAwareness(int value);

    [DllImport("user32.dll")] public static extern bool OpenClipboard(IntPtr hWndNewOwner);
    [DllImport("user32.dll")] public static extern bool CloseClipboard();
    [DllImport("user32.dll")] public static extern bool EmptyClipboard();
    [DllImport("user32.dll")] public static extern IntPtr GetClipboardData(uint uFormat);
    [DllImport("user32.dll")] public static extern IntPtr SetClipboardData(uint uFormat, IntPtr hMem);
    [DllImport("user32.dll")] public static extern bool IsClipboardFormatAvailable(uint format);
    [DllImport("kernel32.dll")] public static extern IntPtr GlobalAlloc(uint uFlags, UIntPtr dwBytes);
    [DllImport("kernel32.dll")] public static extern IntPtr GlobalLock(IntPtr hMem);
    [DllImport("kernel32.dll")] public static extern bool GlobalUnlock(IntPtr hMem);

    private const uint CF_UNICODETEXT = 13;
    private const uint GMEM_MOVEABLE = 0x0002;
    private const uint KEYEVENTF_KEYUP = 0x0002;
    private const byte VK_CONTROL = 0x11;
    private const byte VK_RETURN = 0x0D;
    private const byte VK_A = 0x41;
    private const byte VK_V = 0x56;

    private static readonly Regex CjkRegex = new Regex(@"[\u4e00-\u9fff\u3400-\u4dbf]", RegexOptions.Compiled);
    private static readonly Regex RichClassRegex = new Regex(
        @"mention|quote|excerpt|chip|pill|badge|attachment|blockquote|widget|reference|file-pill|pasted",
        RegexOptions.IgnoreCase | RegexOptions.Compiled);
    private static readonly Regex NonTranslatableEditRegex = new Regex(
        @"search|find|filter|搜索|查找|筛选|rename|重命名|folder|path|directory|file\s*name|api.?key|token|password|email|url|http|branch|model|port|proxy",
        RegexOptions.IgnoreCase | RegexOptions.Compiled);

    private static IntPtr lastPokedHwnd = IntPtr.Zero;
    private static int[] lastFocusedPromptRuntimeId = null;
    private static string lastFocusedPane = "main"; // "main" | "side"
    private static string lastFocusedLabel = "主聊天框";

    public static void EnableDpiAwareness()
    {
        try { SetProcessDpiAwareness(2); } catch { }
    }

    public static Process FindClaudeProcess()
    {
        try
        {
            var procs = Process.GetProcessesByName("Claude");
            Process fallback = null;
            foreach (var p in procs)
            {
                try
                {
                    if (p.MainWindowHandle != IntPtr.Zero && IsWindowVisible(p.MainWindowHandle))
                    {
                        return p;
                    }
                    if (p.MainWindowHandle != IntPtr.Zero && fallback == null)
                    {
                        fallback = p;
                    }
                }
                catch { }
            }
            return fallback;
        }
        catch
        {
            return null;
        }
    }

    public static void EnsureAccessibilityEnabled(IntPtr hwnd)
    {
        if (hwnd == IntPtr.Zero || hwnd == lastPokedHwnd) return;
        IntPtr r;
        SendMessageTimeout(hwnd, 0x003D, IntPtr.Zero, new IntPtr(-4), 2, 800, out r);
        EnumChildWindows(hwnd, (child, lp) => {
            IntPtr cr;
            SendMessageTimeout(child, 0x003D, IntPtr.Zero, new IntPtr(-4), 2, 500, out cr);
            return true;
        }, IntPtr.Zero);
        lastPokedHwnd = hwnd;
    }

    private static bool SameRuntimeId(int[] a, int[] b)
    {
        if (a == null || b == null || a.Length != b.Length) return false;
        for (int i = 0; i < a.Length; i++)
        {
            if (a[i] != b[i]) return false;
        }
        return true;
    }

    private static bool IsPromptEdit(AutomationElement el)
    {
        if (el == null) return false;
        try
        {
            if (el.Current.ControlType != ControlType.Edit) return false;
            string cls = el.Current.ClassName ?? "";
            string name = el.Current.Name ?? "";
            return cls.IndexOf("ProseMirror", StringComparison.OrdinalIgnoreCase) >= 0 ||
                   name.IndexOf("prompt", StringComparison.OrdinalIgnoreCase) >= 0 ||
                   name.IndexOf("Claude", StringComparison.OrdinalIgnoreCase) >= 0 ||
                   name.IndexOf("Reply", StringComparison.OrdinalIgnoreCase) >= 0;
        }
        catch
        {
            return false;
        }
    }

    private static bool IsCommentEdit(AutomationElement el)
    {
        if (el == null) return false;
        try
        {
            if (IsPromptEdit(el)) return false;

            // Verify element belongs to Claude.exe
            int pid = el.Current.ProcessId;
            if (pid > 0)
            {
                try
                {
                    var proc = Process.GetProcessById(pid);
                    if (proc == null || !string.Equals(proc.ProcessName, "Claude", StringComparison.OrdinalIgnoreCase))
                    {
                        return false;
                    }
                }
                catch { }
            }

            var ct = el.Current.ControlType;
            bool isEditableType = (ct == ControlType.Edit);
            if (!isEditableType)
            {
                // Some custom contenteditable/textarea popovers report ControlType.Document or Custom
                if (ct == ControlType.Button || ct == ControlType.MenuItem || ct == ControlType.Hyperlink ||
                    ct == ControlType.ListItem || ct == ControlType.RadioButton || ct == ControlType.CheckBox ||
                    ct == ControlType.TabItem || ct == ControlType.Text)
                {
                    return false;
                }
                object vpCheck;
                if (el.TryGetCurrentPattern(ValuePattern.Pattern, out vpCheck))
                {
                    var vp = (ValuePattern)vpCheck;
                    if (!vp.Current.IsReadOnly) isEditableType = true;
                }
            }
            if (!isEditableType) return false;
            if (el.Current.IsPassword) return false;

            // Reject read-only ValuePattern controls
            object vpObj;
            if (el.TryGetCurrentPattern(ValuePattern.Pattern, out vpObj))
            {
                try { if (((ValuePattern)vpObj).Current.IsReadOnly) return false; } catch { }
            }

            string name = el.Current.Name ?? "";
            string cls = el.Current.ClassName ?? "";
            string help = "";
            try { help = el.Current.HelpText ?? ""; } catch { }
            string combined = name + " " + cls + " " + help;
            if (NonTranslatableEditRegex.IsMatch(combined)) return false;

            // Reject left navigation sidebar inputs (e.g., chat search/rename), accept everything else inside Claude
            var walker = TreeWalker.ControlViewWalker;
            var cur = walker.GetParent(el);
            for (int up = 0; up < 30 && cur != null; up++)
            {
                try
                {
                    string ancName = cur.Current.Name ?? "";
                    if ((string.Equals(ancName, "Sidebar", StringComparison.OrdinalIgnoreCase) ||
                         string.Equals(ancName, "Navigation", StringComparison.OrdinalIgnoreCase)) &&
                        ancName.IndexOf("Side chat", StringComparison.OrdinalIgnoreCase) < 0)
                    {
                        return false;
                    }
                    cur = walker.GetParent(cur);
                }
                catch { break; }
            }

            return true;
        }
        catch { }
        return false;
    }

    private static string GetPromptPane(AutomationElement el)
    {
        if (el == null) return "main";
        try
        {
            string name = el.Current.Name ?? "";
            if (name.IndexOf("Side chat", StringComparison.OrdinalIgnoreCase) >= 0 ||
                name.IndexOf("侧边", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                return "side";
            }
        }
        catch { }
        return "main";
    }

    private static string GetPaneLabel(string pane)
    {
        if (pane == "side") return "侧边栏聊天";
        if (pane == "comment") return "划词注释";
        return "主聊天框";
    }

    private static AutomationElement ResolveFocusedEditable(out string inputKind, out string pane)
    {
        inputKind = "";
        pane = lastFocusedPane;
        try
        {
            var focused = AutomationElement.FocusedElement;
            if (focused == null) return null;
            var walker = TreeWalker.ControlViewWalker;
            var cur = focused;
            for (int up = 0; up < 5 && cur != null; up++)
            {
                if (IsPromptEdit(cur))
                {
                    inputKind = "prompt";
                    pane = GetPromptPane(cur);
                    try { lastFocusedPromptRuntimeId = cur.GetRuntimeId(); } catch { }
                    lastFocusedPane = pane;
                    lastFocusedLabel = GetPaneLabel(pane);
                    return cur;
                }
                if (IsCommentEdit(cur))
                {
                    inputKind = "comment";
                    pane = "comment";
                    return cur;
                }
                cur = walker.GetParent(cur);
            }
        }
        catch { }
        return null;
    }

    private static List<AutomationElement> FindAllPromptEdits(AutomationElement root)
    {
        var list = new List<AutomationElement>();
        try
        {
            var editCond = new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit);
            var edits = root.FindAll(TreeScope.Descendants, editCond);
            for (int i = 0; i < edits.Count; i++)
            {
                if (IsPromptEdit(edits[i])) list.Add(edits[i]);
            }
        }
        catch { }
        return list;
    }

    private static AutomationElement FindSideChatEdit(AutomationElement root)
    {
        var all = FindAllPromptEdits(root);
        foreach (var e in all)
        {
            if (GetPromptPane(e) == "side") return e;
        }
        return null;
    }

    private static bool TryGetSideChatPaneRect(AutomationElement root, out System.Windows.Rect sideRect)
    {
        sideRect = System.Windows.Rect.Empty;
        var sideEdit = FindSideChatEdit(root);
        if (sideEdit == null) return false;

        var walker = TreeWalker.ControlViewWalker;
        var anc = sideEdit;
        AutomationElement best = sideEdit;
        for (int up = 1; up <= 6 && anc != null; up++)
        {
            try { anc = walker.GetParent(anc); } catch { break; }
            if (anc == null) break;
            if (CountPromptEditsInScope(anc) > 1) break;
            best = anc;
        }
        try
        {
            var r = best.Current.BoundingRectangle;
            if (!r.IsEmpty && r.Width > 50 && r.Height > 50)
            {
                sideRect = r;
                return true;
            }
        }
        catch { }
        return false;
    }

    private static AutomationElement ResolveTargetEdit(
        AutomationElement root,
        string preferredPane,
        out bool isCurrentlyFocused,
        out string inputKind,
        out string resolvedPane)
    {
        isCurrentlyFocused = false;
        inputKind = "prompt";
        resolvedPane = lastFocusedPane;

        // Explicit pane request (e.g. from Companion's dedicated Main or Side quick-send box)
        if (preferredPane == "main" || preferredPane == "side")
        {
            var allEdits = FindAllPromptEdits(root);
            foreach (var e in allEdits)
            {
                if (GetPromptPane(e) == preferredPane)
                {
                    resolvedPane = preferredPane;
                    inputKind = "prompt";
                    try
                    {
                        string fk, fp;
                        var focused = ResolveFocusedEditable(out fk, out fp);
                        if (focused != null && SameRuntimeId(focused.GetRuntimeId(), e.GetRuntimeId()))
                        {
                            isCurrentlyFocused = true;
                        }
                    }
                    catch { }
                    return e;
                }
            }
        }

        // 1. Live focused editable (ProseMirror prompt OR inline comment box!)
        string fKind, fPane;
        var focusedEl = ResolveFocusedEditable(out fKind, out fPane);
        if (focusedEl != null)
        {
            isCurrentlyFocused = true;
            inputKind = fKind;
            resolvedPane = fPane;
            return focusedEl;
        }

        // 2. Match last-focused prompt editor by RuntimeId
        var edits = FindAllPromptEdits(root);
        if (lastFocusedPromptRuntimeId != null)
        {
            foreach (var e in edits)
            {
                try
                {
                    if (SameRuntimeId(e.GetRuntimeId(), lastFocusedPromptRuntimeId))
                    {
                        resolvedPane = GetPromptPane(e);
                        lastFocusedPane = resolvedPane;
                        lastFocusedLabel = GetPaneLabel(resolvedPane);
                        return e;
                    }
                }
                catch { }
            }
        }

        // 3. Fallback: prefer an editor with non-empty text, else first prompt edit
        foreach (var e in edits)
        {
            if (!string.IsNullOrWhiteSpace(ExtractEditText(e)))
            {
                resolvedPane = GetPromptPane(e);
                lastFocusedPane = resolvedPane;
                lastFocusedLabel = GetPaneLabel(resolvedPane);
                return e;
            }
        }

        if (edits.Count > 0)
        {
            resolvedPane = GetPromptPane(edits[0]);
            lastFocusedPane = resolvedPane;
            lastFocusedLabel = GetPaneLabel(resolvedPane);
            return edits[0];
        }
        return null;
    }

    public static Dictionary<string, object> GetStatus()
    {
        var res = new Dictionary<string, object>();
        var p = FindClaudeProcess();
        if (p == null || p.MainWindowHandle == IntPtr.Zero)
        {
            res["found"] = false;
            return res;
        }

        IntPtr hwnd = p.MainWindowHandle;
        EnsureAccessibilityEnabled(hwnd);

        RECT rect;
        GetWindowRect(hwnd, out rect);

        IntPtr fg = GetForegroundWindow();
        uint fgPid = 0;
        if (fg != IntPtr.Zero) GetWindowThreadProcessId(fg, out fgPid);

        bool isFg = (fg == hwnd) || (fgPid == (uint)p.Id);
        if (!isFg && fgPid != 0)
        {
            try
            {
                var fgProc = Process.GetProcessById((int)fgPid);
                if (fgProc != null && string.Equals(fgProc.ProcessName, "Claude", StringComparison.OrdinalIgnoreCase))
                {
                    isFg = true;
                }
            }
            catch { }
        }

        IntPtr hMon = MonitorFromWindow(hwnd, 2);
        var mi = new MONITORINFO();
        mi.cbSize = Marshal.SizeOf(typeof(MONITORINFO));
        GetMonitorInfo(hMon, ref mi);

        bool hasSideChat = false;
        try
        {
            var root = AutomationElement.FromHandle(hwnd);
            hasSideChat = (FindSideChatEdit(root) != null);
        }
        catch { }

        res["found"] = true;
        res["pid"] = p.Id;
        res["hwnd"] = hwnd.ToInt64();
        res["title"] = p.MainWindowTitle ?? "";
        res["isForeground"] = isFg;
        res["isMinimized"] = IsIconic(hwnd);
        res["isMaximized"] = IsZoomed(hwnd);
        res["hasSideChat"] = hasSideChat;
        res["activePane"] = hasSideChat ? lastFocusedPane : "main";
        res["targetLabel"] = hasSideChat ? lastFocusedLabel : "主聊天框";
        res["rect"] = new Dictionary<string, int> {
            { "left", rect.Left }, { "top", rect.Top }, { "right", rect.Right }, { "bottom", rect.Bottom },
            { "width", rect.Right - rect.Left }, { "height", rect.Bottom - rect.Top }
        };
        res["workArea"] = new Dictionary<string, int> {
            { "left", mi.rcWork.Left }, { "top", mi.rcWork.Top }, { "right", mi.rcWork.Right }, { "bottom", mi.rcWork.Bottom },
            { "width", mi.rcWork.Right - mi.rcWork.Left }, { "height", mi.rcWork.Bottom - mi.rcWork.Top }
        };
        return res;
    }

    public static bool IsImeCandidateVisible()
    {
        bool found = false;
        EnumWindows((hWnd, lp) => {
            if (!IsWindowVisible(hWnd)) return true;
            var sb = new StringBuilder(128);
            GetClassName(hWnd, sb, 128);
            string cls = sb.ToString();
            if (string.IsNullOrEmpty(cls)) return true;
            if (cls.IndexOf("Candidate", StringComparison.OrdinalIgnoreCase) >= 0 ||
                cls.IndexOf("MSCandUI", StringComparison.OrdinalIgnoreCase) >= 0 ||
                cls.IndexOf("Sogou_Candidate", StringComparison.OrdinalIgnoreCase) >= 0 ||
                cls.IndexOf("SoPY_Comp", StringComparison.OrdinalIgnoreCase) >= 0 ||
                cls.IndexOf("QQPYCand", StringComparison.OrdinalIgnoreCase) >= 0 ||
                cls.IndexOf("WeType", StringComparison.OrdinalIgnoreCase) >= 0 ||
                cls.IndexOf("BaiduIME", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                RECT r;
                if (GetWindowRect(hWnd, out r) && (r.Right - r.Left) > 10 && (r.Bottom - r.Top) > 10)
                {
                    found = true;
                    return false;
                }
            }
            return true;
        }, IntPtr.Zero);
        return found;
    }

    private static string ExtractEditText(AutomationElement el, bool preferValuePattern = false)
    {
        if (el == null) return "";
        if (preferValuePattern)
        {
            try
            {
                object vp;
                if (el.TryGetCurrentPattern(ValuePattern.Pattern, out vp))
                {
                    var val = ((ValuePattern)vp).Current.Value;
                    if (!string.IsNullOrEmpty(val)) return val.Replace("\r\n", "\n").TrimEnd('\r', '\n');
                }
            }
            catch { }
        }
        try
        {
            object tp;
            if (el.TryGetCurrentPattern(TextPattern.Pattern, out tp))
            {
                var textPattern = (TextPattern)tp;
                string txt = textPattern.DocumentRange.GetText(-1);
                if (txt != null) return txt.Replace("\r\n", "\n").TrimEnd('\r', '\n');
            }
        }
        catch { }
        try
        {
            object vp;
            if (el.TryGetCurrentPattern(ValuePattern.Pattern, out vp))
            {
                var val = ((ValuePattern)vp).Current.Value;
                if (val != null) return val.Replace("\r\n", "\n").TrimEnd('\r', '\n');
            }
        }
        catch { }
        return "";
    }

    private static void WalkEditRuns(
        AutomationElement node,
        bool insideRich,
        List<AutomationElement> chineseRunElements,
        List<string> chineseRunTexts,
        ref bool hasRichNodes,
        ref bool hasNonChineseBlock,
        int depth)
    {
        if (node == null || depth > 12) return;
        ControlType ct;
        string cls = "";
        string name = "";
        try
        {
            ct = node.Current.ControlType;
            cls = node.Current.ClassName ?? "";
            name = node.Current.Name ?? "";
        }
        catch { return; }

        bool nodeIsRich = insideRich;
        if (depth > 0)
        {
            if (ct == ControlType.Button || ct == ControlType.Image || ct == ControlType.Hyperlink ||
                ct == ControlType.Custom || ct == ControlType.DataItem || RichClassRegex.IsMatch(cls))
            {
                hasRichNodes = true;
                nodeIsRich = true;
            }
        }

        if (ct == ControlType.Text)
        {
            string trimmed = (name ?? "").Trim();
            if (!string.IsNullOrEmpty(trimmed))
            {
                if (!nodeIsRich && CjkRegex.IsMatch(trimmed))
                {
                    chineseRunElements.Add(node);
                    chineseRunTexts.Add(trimmed);
                }
                else if (trimmed.Length >= 3)
                {
                    hasNonChineseBlock = true;
                }
            }
            return;
        }

        var walker = TreeWalker.ControlViewWalker;
        AutomationElement child = null;
        try { child = walker.GetFirstChild(node); } catch { return; }
        while (child != null)
        {
            WalkEditRuns(child, nodeIsRich, chineseRunElements, chineseRunTexts, ref hasRichNodes, ref hasNonChineseBlock, depth + 1);
            try { child = walker.GetNextSibling(child); } catch { break; }
        }
    }

    public static Dictionary<string, object> ReadInput()
    {
        var res = new Dictionary<string, object>();
        res["ok"] = false;
        res["isPromptFocused"] = false;
        res["inputKind"] = "prompt";
        res["pane"] = lastFocusedPane;
        res["imeOpen"] = IsImeCandidateVisible();
        res["text"] = "";
        res["targetLabel"] = lastFocusedLabel;
        res["hasRichNodes"] = false;
        res["chineseRuns"] = new List<string>();

        var p = FindClaudeProcess();
        if (p == null || p.MainWindowHandle == IntPtr.Zero) return res;

        try
        {
            EnsureAccessibilityEnabled(p.MainWindowHandle);
            try
            {
                var rawF = AutomationElement.FocusedElement;
                if (rawF != null)
                {
                    res["rawFocusCt"] = rawF.Current.ControlType.ProgrammaticName;
                    res["rawFocusName"] = rawF.Current.Name ?? "";
                    res["rawFocusClass"] = rawF.Current.ClassName ?? "";
                }
            }
            catch { }
            var root = AutomationElement.FromHandle(p.MainWindowHandle);
            bool focusedNow = false;
            string inputKind;
            string pane;
            var targetEdit = ResolveTargetEdit(root, "", out focusedNow, out inputKind, out pane);

            if (targetEdit != null)
            {
                string rawText = ExtractEditText(targetEdit, inputKind == "comment");
                bool hasRich = false;
                bool hasNonCjk = false;
                var runEls = new List<AutomationElement>();
                var runTexts = new List<string>();

                // Record lightweight diagnostic info about the focused element
                try
                {
                    res["focusControlType"] = targetEdit.Current.ControlType.ProgrammaticName;
                    res["focusName"] = targetEdit.Current.Name ?? "";
                    res["focusClass"] = targetEdit.Current.ClassName ?? "";
                }
                catch { }

                // Only run rich-node inspection on ProseMirror prompts (comment boxes are plain single/multi-line inputs)
                if (inputKind == "prompt")
                {
                    hasRich = rawText.IndexOf('\uFFFC') >= 0;
                    try
                    {
                        object tpObj;
                        if (targetEdit.TryGetCurrentPattern(TextPattern.Pattern, out tpObj))
                        {
                            var children = ((TextPattern)tpObj).DocumentRange.GetChildren();
                            if (children != null && children.Length > 0) hasRich = true;
                        }
                    }
                    catch { }
                    WalkEditRuns(targetEdit, false, runEls, runTexts, ref hasRich, ref hasNonCjk, 0);
                }

                bool useSurgical = (inputKind == "prompt") && (hasRich || (hasNonCjk && runTexts.Count > 0));

                res["ok"] = true;
                res["isPromptFocused"] = focusedNow;
                res["inputKind"] = inputKind;
                res["pane"] = pane == "comment" ? lastFocusedPane : pane;
                res["targetLabel"] = GetPaneLabel(pane);
                res["text"] = rawText.Replace("\uFFFC", "").Trim();
                res["hasRichNodes"] = useSurgical;
                res["chineseRuns"] = runTexts;
            }
        }
        catch (Exception ex)
        {
            res["error"] = ex.Message;
        }
        return res;
    }

    private static string GetClipboardTextSafe()
    {
        for (int attempt = 0; attempt < 5; attempt++)
        {
            if (OpenClipboard(IntPtr.Zero))
            {
                try
                {
                    if (!IsClipboardFormatAvailable(CF_UNICODETEXT)) return null;
                    IntPtr hData = GetClipboardData(CF_UNICODETEXT);
                    if (hData == IntPtr.Zero) return null;
                    IntPtr ptr = GlobalLock(hData);
                    if (ptr == IntPtr.Zero) return null;
                    try { return Marshal.PtrToStringUni(ptr); }
                    finally { GlobalUnlock(hData); }
                }
                finally { CloseClipboard(); }
            }
            Thread.Sleep(20);
        }
        return null;
    }

    private static bool SetClipboardTextSafe(string text)
    {
        if (text == null) text = "";
        for (int attempt = 0; attempt < 6; attempt++)
        {
            if (OpenClipboard(IntPtr.Zero))
            {
                try
                {
                    EmptyClipboard();
                    byte[] bytes = Encoding.Unicode.GetBytes(text + "\0");
                    IntPtr hGlobal = GlobalAlloc(GMEM_MOVEABLE, (UIntPtr)bytes.Length);
                    if (hGlobal == IntPtr.Zero) return false;
                    IntPtr ptr = GlobalLock(hGlobal);
                    if (ptr == IntPtr.Zero) return false;
                    try { Marshal.Copy(bytes, 0, ptr, bytes.Length); }
                    finally { GlobalUnlock(hGlobal); }
                    SetClipboardData(CF_UNICODETEXT, hGlobal);
                    return true;
                }
                finally { CloseClipboard(); }
            }
            Thread.Sleep(25);
        }
        return false;
    }

    private static void SendCtrlKey(byte vk)
    {
        keybd_event(VK_CONTROL, 0, 0, UIntPtr.Zero);
        Thread.Sleep(15);
        keybd_event(vk, 0, 0, UIntPtr.Zero);
        Thread.Sleep(15);
        keybd_event(vk, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
        Thread.Sleep(15);
        keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
    }

    public static void SendRawEnter()
    {
        keybd_event(VK_RETURN, 0, 0, UIntPtr.Zero);
        Thread.Sleep(15);
        keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
    }

    private static int CountPromptEditsInScope(AutomationElement scope)
    {
        int count = 0;
        try
        {
            var cond = new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit);
            var edits = scope.FindAll(TreeScope.Descendants, cond);
            for (int i = 0; i < edits.Count; i++)
            {
                if (IsPromptEdit(edits[i])) count++;
            }
        }
        catch { }
        return count;
    }

    private static bool InvokeScopedSendButton(AutomationElement targetEdit)
    {
        var walker = TreeWalker.ControlViewWalker;
        var anc = targetEdit;
        for (int up = 1; up <= 6 && anc != null; up++)
        {
            try { anc = walker.GetParent(anc); } catch { break; }
            if (anc == null) break;
            if (CountPromptEditsInScope(anc) > 1) break;

            try
            {
                var btnCond = new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button);
                var btns = anc.FindAll(TreeScope.Descendants, btnCond);
                for (int i = btns.Count - 1; i >= 0; i--)
                {
                    var b = btns[i];
                    string bn = (b.Current.Name ?? "").Trim();
                    if (b.Current.IsEnabled &&
                        (bn.IndexOf("Send message", StringComparison.OrdinalIgnoreCase) >= 0 ||
                         string.Equals(bn, "Send", StringComparison.OrdinalIgnoreCase) ||
                         bn.IndexOf("发送", StringComparison.OrdinalIgnoreCase) >= 0))
                    {
                        object ip;
                        if (b.TryGetCurrentPattern(InvokePattern.Pattern, out ip))
                        {
                            ((InvokePattern)ip).Invoke();
                            return true;
                        }
                    }
                }
            }
            catch { }
        }
        return false;
    }

    private static bool TrySurgicalReplaceRuns(AutomationElement targetEdit, List<Dictionary<string, string>> replacements)
    {
        if (replacements == null || replacements.Count == 0) return false;
        object tpObj;
        if (!targetEdit.TryGetCurrentPattern(TextPattern.Pattern, out tpObj)) return false;
        var tp = (TextPattern)tpObj;

        bool hasRich = false;
        bool hasNonCjk = false;
        var runEls = new List<AutomationElement>();
        var runTexts = new List<string>();
        WalkEditRuns(targetEdit, false, runEls, runTexts, ref hasRich, ref hasNonCjk, 0);

        int replacedCount = 0;

        for (int i = replacements.Count - 1; i >= 0; i--)
        {
            string orig = replacements[i].ContainsKey("original") ? (replacements[i]["original"] ?? "") : "";
            string trans = replacements[i].ContainsKey("translated") ? (replacements[i]["translated"] ?? "") : "";
            if (string.IsNullOrEmpty(orig) || string.IsNullOrEmpty(trans)) continue;

            TextPatternRange rangeToSelect = null;
            if (i < runEls.Count && string.Equals(runTexts[i], orig, StringComparison.Ordinal))
            {
                try { rangeToSelect = tp.RangeFromChild(runEls[i]); } catch { }
            }

            bool selectedOk = false;
            if (rangeToSelect != null)
            {
                try
                {
                    rangeToSelect.Select();
                    Thread.Sleep(35);
                    var sels = tp.GetSelection();
                    if (sels != null && sels.Length > 0 && !string.IsNullOrEmpty((sels[0].GetText(-1) ?? "").Trim()))
                    {
                        selectedOk = true;
                    }
                }
                catch { }
            }

            if (!selectedOk)
            {
                try
                {
                    var found = tp.DocumentRange.FindText(orig, true, false);
                    if (found != null)
                    {
                        found.Select();
                        Thread.Sleep(35);
                        var sels = tp.GetSelection();
                        if (sels != null && sels.Length > 0 && !string.IsNullOrEmpty((sels[0].GetText(-1) ?? "").Trim()))
                        {
                            selectedOk = true;
                        }
                    }
                }
                catch { }
            }

            if (selectedOk && SetClipboardTextSafe(trans))
            {
                SendCtrlKey(VK_V);
                Thread.Sleep(75);
                replacedCount++;
            }
        }

        return replacedCount > 0;
    }

    public static Dictionary<string, object> ReplaceInputAndSend(
        string text,
        bool shouldSend,
        List<Dictionary<string, string>> replacements,
        string preferredPane)
    {
        var res = new Dictionary<string, object>();
        res["ok"] = false;
        var p = FindClaudeProcess();
        if (p == null || p.MainWindowHandle == IntPtr.Zero)
        {
            res["error"] = "未找到正在运行的官方 Claude 客户端窗口";
            return res;
        }

        string prevClip = GetClipboardTextSafe();
        try
        {
            EnsureAccessibilityEnabled(p.MainWindowHandle);
            // Only activate Claude window if it is NOT already foreground (avoid blurring inline comment popovers!)
            IntPtr fgNow = GetForegroundWindow();
            uint fgPid = 0;
            if (fgNow != IntPtr.Zero) GetWindowThreadProcessId(fgNow, out fgPid);
            bool claudeAlreadyFg = (fgNow == p.MainWindowHandle) || (fgPid == (uint)p.Id);
            if (!claudeAlreadyFg && fgPid != 0)
            {
                try
                {
                    var fp = Process.GetProcessById((int)fgPid);
                    if (fp != null && string.Equals(fp.ProcessName, "Claude", StringComparison.OrdinalIgnoreCase))
                    {
                        claudeAlreadyFg = true;
                    }
                }
                catch { }
            }
            if (!claudeAlreadyFg)
            {
                SetForegroundWindow(p.MainWindowHandle);
                Thread.Sleep(40);
            }

            var root = AutomationElement.FromHandle(p.MainWindowHandle);
            bool alreadyFocused = false;
            string inputKind;
            string pane;
            var targetEdit = ResolveTargetEdit(root, preferredPane ?? "", out alreadyFocused, out inputKind, out pane);
            if (targetEdit == null)
            {
                res["error"] = "未找到 Claude 输入框";
                return res;
            }

            res["inputKind"] = inputKind;
            res["pane"] = pane == "comment" ? lastFocusedPane : pane;
            res["targetLabel"] = GetPaneLabel(pane);

            if (!alreadyFocused)
            {
                try { targetEdit.SetFocus(); } catch { }
                Thread.Sleep(45);
            }

            bool usedSurgical = false;
            if (inputKind == "prompt" && replacements != null && replacements.Count > 0)
            {
                usedSurgical = TrySurgicalReplaceRuns(targetEdit, replacements);
            }

            if (!usedSurgical)
            {
                if (!SetClipboardTextSafe(text))
                {
                    res["error"] = "无法写入系统剪贴板";
                    return res;
                }
                SendCtrlKey(VK_A);
                Thread.Sleep(35);
                SendCtrlKey(VK_V);
                Thread.Sleep(95);
            }

            res["mode"] = usedSurgical ? "surgical" : "full";

            if (shouldSend)
            {
                if (inputKind == "comment")
                {
                    // Inline highlight comment popover: commit strictly with Enter so it attaches to the chat box!
                    SendRawEnter();
                    res["sentVia"] = "comment-enter";
                }
                else
                {
                    bool invoked = InvokeScopedSendButton(targetEdit);
                    if (!invoked)
                    {
                        try { targetEdit.SetFocus(); } catch { }
                        Thread.Sleep(25);
                        SendRawEnter();
                    }
                    res["sentVia"] = invoked ? "scoped-uia-invoke" : "focused-key-enter";
                }
            }

            res["ok"] = true;
        }
        catch (Exception ex)
        {
            res["error"] = ex.Message;
        }
        finally
        {
            if (prevClip != null)
            {
                Thread.Sleep(260);
                SetClipboardTextSafe(prevClip);
            }
        }
        return res;
    }

    private static AutomationElement FindMainDocument(AutomationElement root)
    {
        var docCond = new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Document);
        var docs = root.FindAll(TreeScope.Descendants, docCond);
        AutomationElement best = null;
        for (int i = 0; i < docs.Count; i++)
        {
            var d = docs[i];
            try
            {
                string name = d.Current.Name ?? "";
                if (!string.IsNullOrEmpty(name)) return d;
                best = d;
            }
            catch { }
        }
        return best;
    }

    private static void CollectSegments(AutomationElement node, List<Dictionary<string, string>> segments, int depth)
    {
        if (node == null || depth > 28) return;
        ControlType ct;
        string cls = "";
        string name = "";
        try
        {
            ct = node.Current.ControlType;
            cls = node.Current.ClassName ?? "";
            name = node.Current.Name ?? "";
        }
        catch { return; }

        if (ct == ControlType.Button || ct == ControlType.MenuItem || ct == ControlType.ComboBox || ct == ControlType.ToolBar)
        {
            return;
        }

        if (cls.IndexOf("code-block", StringComparison.OrdinalIgnoreCase) >= 0 ||
            cls.IndexOf("language-", StringComparison.OrdinalIgnoreCase) >= 0 ||
            cls.IndexOf("prism", StringComparison.OrdinalIgnoreCase) >= 0 ||
            cls.IndexOf("hljs", StringComparison.OrdinalIgnoreCase) >= 0)
        {
            string codeText = CollectRawText(node, 0).Trim();
            if (!string.IsNullOrEmpty(codeText))
            {
                segments.Add(new Dictionary<string, string> { { "type", "code" }, { "text", codeText } });
            }
            return;
        }

        if (ct == ControlType.Text)
        {
            string trimmed = name.Trim();
            if (!string.IsNullOrEmpty(trimmed))
            {
                if (segments.Count > 0 && segments[segments.Count - 1]["type"] == "inline")
                {
                    segments[segments.Count - 1]["text"] += trimmed;
                }
                else
                {
                    segments.Add(new Dictionary<string, string> { { "type", "inline" }, { "text", trimmed } });
                }
            }
            return;
        }

        bool isBlock = (ct == ControlType.Group || ct == ControlType.ListItem || ct == ControlType.DataItem);
        int beforeCount = segments.Count;

        var walker = TreeWalker.ControlViewWalker;
        AutomationElement child = null;
        try { child = walker.GetFirstChild(node); } catch { return; }
        while (child != null)
        {
            CollectSegments(child, segments, depth + 1);
            try { child = walker.GetNextSibling(child); } catch { break; }
        }

        if (isBlock && segments.Count > beforeCount && segments[segments.Count - 1]["type"] == "inline")
        {
            segments[segments.Count - 1]["type"] = "text";
        }
    }

    private static string CollectRawText(AutomationElement node, int depth)
    {
        if (node == null || depth > 20) return "";
        var sb = new StringBuilder();
        try
        {
            if (node.Current.ControlType == ControlType.Button) return "";
            if (node.Current.ControlType == ControlType.Text)
            {
                return node.Current.Name ?? "";
            }
        }
        catch { return ""; }

        var walker = TreeWalker.ControlViewWalker;
        AutomationElement child = null;
        try { child = walker.GetFirstChild(node); } catch { return ""; }
        while (child != null)
        {
            sb.Append(CollectRawText(child, depth + 1));
            try { child = walker.GetNextSibling(child); } catch { break; }
        }
        return sb.ToString();
    }

    private static string DetectElementPane(AutomationElement el, bool hasSideRect, System.Windows.Rect sideRect)
    {
        if (!hasSideRect) return "main";
        try
        {
            var r = el.Current.BoundingRectangle;
            if (!r.IsEmpty)
            {
                double centerX = r.Left + r.Width / 2.0;
                if (centerX >= sideRect.Left - 10.0 && centerX <= sideRect.Right + 10.0)
                {
                    return "side";
                }
            }
        }
        catch { }
        return "main";
    }

    public static Dictionary<string, object> ScanConversation()
    {
        var res = new Dictionary<string, object>();
        res["ok"] = false;
        res["isStreaming"] = false;
        res["hasSideChat"] = false;
        res["docTitle"] = "";
        res["assistantMessages"] = new List<object>();

        var p = FindClaudeProcess();
        if (p == null || p.MainWindowHandle == IntPtr.Zero) return res;

        try
        {
            EnsureAccessibilityEnabled(p.MainWindowHandle);
            try
            {
                var rawF = AutomationElement.FocusedElement;
                if (rawF != null)
                {
                    res["rawFocusCt"] = rawF.Current.ControlType.ProgrammaticName;
                    res["rawFocusName"] = rawF.Current.Name ?? "";
                    res["rawFocusClass"] = rawF.Current.ClassName ?? "";
                }
            }
            catch { }
            var root = AutomationElement.FromHandle(p.MainWindowHandle);
            var doc = FindMainDocument(root);
            if (doc == null) return res;

            res["docTitle"] = doc.Current.Name ?? "";

            System.Windows.Rect sideRect;
            bool hasSideRect = TryGetSideChatPaneRect(root, out sideRect);
            res["hasSideChat"] = hasSideRect;

            var btnCond = new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button);
            var btns = doc.FindAll(TreeScope.Descendants, btnCond);
            for (int i = 0; i < btns.Count; i++)
            {
                try
                {
                    string bn = btns[i].Current.Name ?? "";
                    if (bn.IndexOf("Stop response", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        bn.IndexOf("Stop generating", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        bn.IndexOf("停止", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        res["isStreaming"] = true;
                        break;
                    }
                }
                catch { }
            }

            var allNodes = doc.FindAll(TreeScope.Descendants, Condition.TrueCondition);
            var responseElements = new List<AutomationElement>();
            var seenIds = new HashSet<string>();

            for (int i = 0; i < allNodes.Count; i++)
            {
                var el = allNodes[i];
                try
                {
                    string cls = el.Current.ClassName ?? "";
                    if (cls.IndexOf("font-claude-response", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        cls.IndexOf("font-claude-message", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        cls.IndexOf("standard-markdown", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        bool isNested = false;
                        var walker = TreeWalker.ControlViewWalker;
                        var cur = walker.GetParent(el);
                        int hops = 0;
                        while (cur != null && hops < 12)
                        {
                            string pCls = cur.Current.ClassName ?? "";
                            if (pCls.IndexOf("font-claude-response", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                pCls.IndexOf("font-claude-message", StringComparison.OrdinalIgnoreCase) >= 0)
                            {
                                isNested = true;
                                break;
                            }
                            cur = walker.GetParent(cur);
                            hops++;
                        }
                        if (!isNested)
                        {
                            int[] rid = el.GetRuntimeId();
                            string key = rid != null ? string.Join(",", rid) : el.GetHashCode().ToString();
                            if (seenIds.Add(key)) responseElements.Add(el);
                        }
                    }
                }
                catch { }
            }

            // Also discover Claude Desktop "Code" tab & Side chat messages via 'Message actions' toolbar buttons
            for (int i = 0; i < btns.Count; i++)
            {
                try
                {
                    string bn = btns[i].Current.Name ?? "";
                    if (string.Equals(bn, "Ask in side chat", StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(bn, "Read aloud", StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(bn, "Copy", StringComparison.OrdinalIgnoreCase))
                    {
                        var walker = TreeWalker.ControlViewWalker;
                        var tb = walker.GetParent(btns[i]);
                        if (tb == null || tb.Current.ControlType != ControlType.ToolBar) continue;
                        var msgGroup = walker.GetParent(tb);
                        if (msgGroup != null)
                        {
                            int[] rid = msgGroup.GetRuntimeId();
                            string key = rid != null ? string.Join(",", rid) : msgGroup.GetHashCode().ToString();
                            if (seenIds.Add(key))
                            {
                                responseElements.Add(msgGroup);
                            }
                        }
                    }
                }
                catch { }
            }

            var messagesOut = new List<object>();
            foreach (var respEl in responseElements)
            {
                var segs = new List<Dictionary<string, string>>();
                CollectSegments(respEl, segs, 0);
                var cleaned = new List<Dictionary<string, string>>();
                foreach (var s in segs)
                {
                    string t = (s["text"] ?? "").Trim();
                    if (string.IsNullOrEmpty(t)) continue;
                    if (t.StartsWith("You said:", StringComparison.OrdinalIgnoreCase))
                    {
                        cleaned.Clear();
                        break;
                    }
                    string kind = s["type"] == "code" ? "code" : "text";
                    cleaned.Add(new Dictionary<string, string> { { "type", kind }, { "text", t } });
                }
                if (cleaned.Count > 0)
                {
                    string msgPane = DetectElementPane(respEl, hasSideRect, sideRect);
                    messagesOut.Add(new Dictionary<string, object> {
                        { "pane", msgPane },
                        { "segments", cleaned }
                    });
                }
            }

            res["assistantMessages"] = messagesOut;
            res["ok"] = true;
        }
        catch (Exception ex)
        {
            res["error"] = ex.Message;
        }
        return res;
    }
}
"@

Add-Type -TypeDefinition $csharp -ReferencedAssemblies @("UIAutomationClient", "UIAutomationTypes", "WindowsBase")
[ClaudeUiaWorker]::EnableDpiAwareness()

$serializer = New-Object System.Web.Script.Serialization.JavaScriptSerializer
$serializer.MaxJsonLength = 33554432

# Signal readiness
[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $line = $line.Trim()
    if (-not $line) { continue }

    try {
        $req = $serializer.DeserializeObject($line)
        $id = $req["id"]
        $cmd = $req["cmd"]
        $data = $null

        if ($cmd -eq "status") {
            $data = [ClaudeUiaWorker]::GetStatus()
        } elseif ($cmd -eq "read_input") {
            $data = [ClaudeUiaWorker]::ReadInput()
        } elseif ($cmd -eq "send_input") {
            $txt = [string]$req["text"]
            $doSend = [bool]$req["send"]
            $prefPane = if ($req.ContainsKey("preferredPane") -and $null -ne $req["preferredPane"]) { [string]$req["preferredPane"] } else { "" }
            $repList = New-Object 'System.Collections.Generic.List[System.Collections.Generic.Dictionary[string,string]]'
            if ($req.ContainsKey("replacements") -and $null -ne $req["replacements"]) {
                foreach ($item in $req["replacements"]) {
                    $d = New-Object 'System.Collections.Generic.Dictionary[string,string]'
                    $d["original"] = [string]$item["original"]
                    $d["translated"] = [string]$item["translated"]
                    $repList.Add($d)
                }
            }
            $data = [ClaudeUiaWorker]::ReplaceInputAndSend($txt, $doSend, $repList, $prefPane)
        } elseif ($cmd -eq "raw_enter") {
            [ClaudeUiaWorker]::SendRawEnter()
            $data = @{ ok = $true }
        } elseif ($cmd -eq "scan") {
            $data = [ClaudeUiaWorker]::ScanConversation()
        } elseif ($cmd -eq "launch_claude") {
            $app = Get-StartApps | Where-Object { $_.Name -like '*Claude*' } | Select-Object -First 1
            if ($app) {
                Start-Process "explorer.exe" ("shell:AppsFolder\" + $app.AppID)
                $data = @{ ok = $true; appId = $app.AppID }
            } else {
                $data = @{ ok = $false; error = "未在开始菜单找到官方 Claude 客户端" }
            }
        } elseif ($cmd -eq "quit") {
            [Console]::Out.WriteLine($serializer.Serialize(@{ id = $id; ok = $true; data = @{ bye = $true } }))
            [Console]::Out.Flush()
            break
        } else {
            $data = @{ ok = $false; error = "Unknown cmd: $cmd" }
        }

        $resp = @{ id = $id; ok = $true; data = $data }
        [Console]::Out.WriteLine($serializer.Serialize($resp))
        [Console]::Out.Flush()
    } catch {
        $errResp = @{ id = $id; ok = $false; error = $_.Exception.Message }
        [Console]::Out.WriteLine($serializer.Serialize($errResp))
        [Console]::Out.Flush()
    }
}
