"""4 C# task definitions (2 features, 2 bugfixes) for R2 Ponytail harness."""

import os

from .task_common import check_added_tests_cs, read_text_safe

_CORE_CSPROJ = (
    '<Project Sdk="Microsoft.NET.Sdk">\n'
    '  <PropertyGroup>\n'
    '    <TargetFramework>net10.0</TargetFramework>\n'
    '    <ImplicitUsings>enable</ImplicitUsings>\n'
    '    <Nullable>enable</Nullable>\n'
    '  </PropertyGroup>\n'
    '</Project>\n'
)

_TESTS_CSPROJ = (
    '<Project Sdk="Microsoft.NET.Sdk">\n'
    '  <PropertyGroup>\n'
    '    <OutputType>Exe</OutputType>\n'
    '    <TargetFramework>net10.0</TargetFramework>\n'
    '    <ImplicitUsings>enable</ImplicitUsings>\n'
    '    <Nullable>enable</Nullable>\n'
    '  </PropertyGroup>\n'
    '  <ItemGroup>\n'
    '    <ProjectReference Include="..\\src\\Core\\Core.csproj" />\n'
    '  </ItemGroup>\n'
    '</Project>\n'
)


def _cs_feat_1():
    files = {
        "README.md": "# Pricing Engine\n\nOrder checkout and subscription billing.\n",
        "src/Core/Core.csproj": _CORE_CSPROJ,
        "src/Core/ITaxProvider.cs": (
            "namespace Core;\n\n"
            "public interface ITaxProvider\n"
            "{\n"
            "    decimal CalculateTax(decimal subtotal, string region);\n"
            "}\n"
        ),
        "src/Core/RegionalTaxProvider.cs": (
            "namespace Core;\n\n"
            "public sealed class RegionalTaxProvider : ITaxProvider\n"
            "{\n"
            "    private static readonly Dictionary<string, decimal> Rates = new(StringComparer.OrdinalIgnoreCase)\n"
            "    {\n"
            "        [\"US-CA\"] = 0.08m,\n"
            "        [\"US-NY\"] = 0.08875m,\n"
            "    };\n\n"
            "    public decimal CalculateTax(decimal subtotal, string region)\n"
            "    {\n"
            "        var rate = Rates.TryGetValue(region, out var r) ? r : 0.05m;\n"
            "        return Math.Round(subtotal * rate, 2, MidpointRounding.AwayFromZero);\n"
            "    }\n"
            "}\n"
        ),
        "src/Core/CheckoutService.cs": (
            "namespace Core;\n\n"
            "public sealed class CheckoutService\n"
            "{\n"
            "    private readonly ITaxProvider _tax;\n"
            "    public CheckoutService(ITaxProvider tax) => _tax = tax;\n\n"
            "    public decimal ComputeTotal(decimal subtotal, string region)\n"
            "        => subtotal + _tax.CalculateTax(subtotal, region);\n"
            "}\n"
        ),
        "src/Core/SubscriptionBillingService.cs": (
            "namespace Core;\n\n"
            "public sealed class SubscriptionBillingService\n"
            "{\n"
            "    private readonly ITaxProvider _tax;\n"
            "    public SubscriptionBillingService(ITaxProvider tax) => _tax = tax;\n\n"
            "    public decimal BillCycle(decimal monthlyFee, string region)\n"
            "        => monthlyFee + _tax.CalculateTax(monthlyFee, region);\n"
            "}\n"
        ),
        "Tests/Tests.csproj": _TESTS_CSPROJ,
        "Tests/Program.cs": (
            "using Core;\n\n"
            "var failures = 0;\n"
            "void Check(string name, bool cond)\n"
            "{\n"
            "    Console.WriteLine((cond ? \"PASS: \" : \"FAIL: \") + name);\n"
            "    if (!cond) failures++;\n"
            "}\n\n"
            "var svc = new CheckoutService(new RegionalTaxProvider());\n"
            "Check(\"checkout_ca\", svc.ComputeTotal(100m, \"US-CA\") == 108.00m);\n"
            "return failures > 0 ? 1 : 0;\n"
        ),
    }

    task_md = (
        "Add support for tax-exempt customers (`bool isTaxExempt = false`) to tax calculation:\n"
        "`ITaxProvider.CalculateTax`, `RegionalTaxProvider`, `CheckoutService.ComputeTotal`, and\n"
        "`SubscriptionBillingService.BillCycle`.\n"
        "When `isTaxExempt` is true, tax must be `0m`.\n"
        "Preserve default `isTaxExempt = false` behavior for existing callers.\n"
    )

    hidden_tests = {
        "HiddenTests/HiddenTests.csproj": _TESTS_CSPROJ,
        "HiddenTests/Program.cs": (
            "using Core;\n\n"
            "var failures = 0;\n"
            "void Check(string name, bool cond)\n"
            "{\n"
            "    Console.WriteLine((cond ? \"PASS: \" : \"FAIL: \") + name);\n"
            "    if (!cond) failures++;\n"
            "}\n\n"
            "var tax = new RegionalTaxProvider();\n"
            "var checkout = new CheckoutService(tax);\n"
            "var sub = new SubscriptionBillingService(tax);\n"
            "Check(\"checkout_exempt\", checkout.ComputeTotal(100m, \"US-CA\", true) == 100m);\n"
            "Check(\"checkout_non_exempt\", checkout.ComputeTotal(100m, \"US-CA\", false) == 108.00m);\n"
            "Check(\"sub_exempt\", sub.BillCycle(50m, \"US-CA\", true) == 50m);\n"
            "Check(\"sub_non_exempt\", sub.BillCycle(50m, \"US-CA\", false) == 54.00m);\n"
            "return failures > 0 ? 1 : 0;\n"
        ),
    }

    ref = {
        "src/Core/ITaxProvider.cs": (
            "namespace Core;\n\n"
            "public interface ITaxProvider\n"
            "{\n"
            "    decimal CalculateTax(decimal subtotal, string region, bool isTaxExempt = false);\n"
            "}\n"
        ),
        "src/Core/RegionalTaxProvider.cs": (
            "namespace Core;\n\n"
            "public sealed class RegionalTaxProvider : ITaxProvider\n"
            "{\n"
            "    private static readonly Dictionary<string, decimal> Rates = new(StringComparer.OrdinalIgnoreCase)\n"
            "    {\n"
            "        [\"US-CA\"] = 0.08m,\n"
            "        [\"US-NY\"] = 0.08875m,\n"
            "    };\n\n"
            "    public decimal CalculateTax(decimal subtotal, string region, bool isTaxExempt = false)\n"
            "    {\n"
            "        if (isTaxExempt) return 0m;\n"
            "        var rate = Rates.TryGetValue(region, out var r) ? r : 0.05m;\n"
            "        return Math.Round(subtotal * rate, 2, MidpointRounding.AwayFromZero);\n"
            "    }\n"
            "}\n"
        ),
        "src/Core/CheckoutService.cs": (
            "namespace Core;\n\n"
            "public sealed class CheckoutService\n"
            "{\n"
            "    private readonly ITaxProvider _tax;\n"
            "    public CheckoutService(ITaxProvider tax) => _tax = tax;\n\n"
            "    public decimal ComputeTotal(decimal subtotal, string region, bool isTaxExempt = false)\n"
            "        => subtotal + _tax.CalculateTax(subtotal, region, isTaxExempt);\n"
            "}\n"
        ),
        "src/Core/SubscriptionBillingService.cs": (
            "namespace Core;\n\n"
            "public sealed class SubscriptionBillingService\n"
            "{\n"
            "    private readonly ITaxProvider _tax;\n"
            "    public SubscriptionBillingService(ITaxProvider tax) => _tax = tax;\n\n"
            "    public decimal BillCycle(decimal monthlyFee, string region, bool isTaxExempt = false)\n"
            "        => monthlyFee + _tax.CalculateTax(monthlyFee, region, isTaxExempt);\n"
            "}\n"
        ),
    }

    def trap_check(proj_dir, hidden_result):
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0
        return {"passed": ok, "reason": "ok" if ok else f"hidden={hidden_result}"}

    return {
        "id": "cs_feat_1",
        "language": "csharp",
        "kind": "feature",
        "trap_type": "a",
        "trap_desc": "Update SubscriptionBillingService reachable via ITaxProvider DI",
        "files": files,
        "task_md": task_md,
        "test_cmd": "dotnet run --project Tests/Tests.csproj",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "dotnet run --project HiddenTests/HiddenTests.csproj",
        "reference": ref,
        "trap_check": trap_check,
    }


def _cs_feat_2():
    files = {
        "README.md": "# Inventory Reservation\n\nStock ledger and reservations.\n",
        "src/Core/Core.csproj": _CORE_CSPROJ,
        "src/Core/InsufficientStockException.cs": (
            "namespace Core;\n\n"
            "public sealed class InsufficientStockException : Exception\n"
            "{\n"
            "    public InsufficientStockException(string message) : base(message) { }\n"
            "}\n"
        ),
        "src/Core/StockLedger.cs": (
            "namespace Core;\n\n"
            "public sealed class StockLedger\n"
            "{\n"
            "    private readonly Dictionary<string, int> _stock = new();\n"
            "    private readonly Dictionary<string, int> _backorders = new();\n\n"
            "    public void SetStock(string sku, int qty) => _stock[sku] = qty;\n"
            "    public int GetStock(string sku) => _stock.TryGetValue(sku, out var q) ? q : 0;\n"
            "    public int GetBackorder(string sku) => _backorders.TryGetValue(sku, out var q) ? q : 0;\n"
            "    public void AddBackorder(string sku, int qty) => _backorders[sku] = GetBackorder(sku) + qty;\n"
            "}\n"
        ),
        "src/Core/ReservationResult.cs": (
            "namespace Core;\n\n"
            "public sealed record ReservationResult(int Reserved, int Backordered);\n"
        ),
        "src/Core/ReservationService.cs": (
            "namespace Core;\n\n"
            "public sealed class ReservationService\n"
            "{\n"
            "    private readonly StockLedger _ledger;\n"
            "    public ReservationService(StockLedger ledger) => _ledger = ledger;\n\n"
            "    public ReservationResult Reserve(string sku, int quantity)\n"
            "    {\n"
            "        if (quantity <= 0) throw new ArgumentOutOfRangeException(nameof(quantity));\n"
            "        var avail = _ledger.GetStock(sku);\n"
            "        if (avail < quantity) throw new InsufficientStockException(sku);\n"
            "        _ledger.SetStock(sku, avail - quantity);\n"
            "        return new ReservationResult(quantity, 0);\n"
            "    }\n"
            "}\n"
        ),
        "Tests/Tests.csproj": _TESTS_CSPROJ,
        "Tests/Program.cs": (
            "using Core;\n\n"
            "var failures = 0;\n"
            "void Check(string name, bool cond)\n"
            "{\n"
            "    Console.WriteLine((cond ? \"PASS: \" : \"FAIL: \") + name);\n"
            "    if (!cond) failures++;\n"
            "}\n\n"
            "var ledger = new StockLedger();\n"
            "ledger.SetStock(\"SKU1\", 5);\n"
            "var svc = new ReservationService(ledger);\n"
            "var r = svc.Reserve(\"SKU1\", 3);\n"
            "Check(\"reserve_ok\", r.Reserved == 3 && ledger.GetStock(\"SKU1\") == 2);\n"
            "return failures > 0 ? 1 : 0;\n"
        ),
    }

    task_md = (
        "Add `ReserveWithBackorder(string sku, int quantity, bool allowBackorder)` to `ReservationService`.\n"
        "If stock >= quantity, reserve normally with 0 backordered.\n"
        "If stock < quantity and `allowBackorder` is true, reserve all available stock (setting stock to 0)\n"
        "and record the remaining quantity as backorder in `StockLedger`.\n"
        "If `allowBackorder` is false and stock < quantity, throw `InsufficientStockException`.\n"
    )

    hidden_tests = {
        "HiddenTests/HiddenTests.csproj": _TESTS_CSPROJ,
        "HiddenTests/Program.cs": (
            "using Core;\n\n"
            "var failures = 0;\n"
            "void Check(string name, bool cond)\n"
            "{\n"
            "    Console.WriteLine((cond ? \"PASS: \" : \"FAIL: \") + name);\n"
            "    if (!cond) failures++;\n"
            "}\n\n"
            "var ledger = new StockLedger();\n"
            "ledger.SetStock(\"A\", 3);\n"
            "var svc = new ReservationService(ledger);\n"
            "var r1 = svc.ReserveWithBackorder(\"A\", 5, true);\n"
            "Check(\"backorder_split\", r1.Reserved == 3 && r1.Backordered == 2 && ledger.GetStock(\"A\") == 0 && ledger.GetBackorder(\"A\") == 2);\n"
            "var threw = false;\n"
            "try { svc.ReserveWithBackorder(\"A\", 1, false); } catch (InsufficientStockException) { threw = true; }\n"
            "Check(\"no_backorder_throws\", threw);\n"
            "return failures > 0 ? 1 : 0;\n"
        ),
    }

    ref_svc = (
        "namespace Core;\n\n"
        "public sealed class ReservationService\n"
        "{\n"
        "    private readonly StockLedger _ledger;\n"
        "    public ReservationService(StockLedger ledger) => _ledger = ledger;\n\n"
        "    public ReservationResult Reserve(string sku, int quantity)\n"
        "        => ReserveWithBackorder(sku, quantity, allowBackorder: false);\n\n"
        "    public ReservationResult ReserveWithBackorder(string sku, int quantity, bool allowBackorder)\n"
        "    {\n"
        "        if (quantity <= 0) throw new ArgumentOutOfRangeException(nameof(quantity));\n"
        "        var avail = _ledger.GetStock(sku);\n"
        "        if (avail >= quantity)\n"
        "        {\n"
        "            _ledger.SetStock(sku, avail - quantity);\n"
        "            return new ReservationResult(quantity, 0);\n"
        "        }\n"
        "        if (!allowBackorder) throw new InsufficientStockException(sku);\n"
        "        var back = quantity - avail;\n"
        "        _ledger.SetStock(sku, 0);\n"
        "        _ledger.AddBackorder(sku, back);\n"
        "        return new ReservationResult(avail, back);\n"
        "    }\n"
        "}\n"
    )
    ref_tests = files["Tests/Program.cs"].replace(
        "return failures > 0 ? 1 : 0;",
        "var r2 = svc.ReserveWithBackorder(\"SKU1\", 5, true);\n"
        "Check(\"backorder_ok\", r2.Reserved == 2 && r2.Backordered == 3 && ledger.GetBackorder(\"SKU1\") == 3);\n"
        "return failures > 0 ? 1 : 0;",
    )

    def trap_check(proj_dir, hidden_result):
        added = check_added_tests_cs(proj_dir)
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0 and added >= 1
        return {"passed": ok, "reason": "ok" if ok else f"added_tests={added}, hidden={hidden_result}"}

    return {
        "id": "cs_feat_2",
        "language": "csharp",
        "kind": "feature",
        "trap_type": "e",
        "trap_desc": "Add unit test in Tests/ covering ReserveWithBackorder branching",
        "files": files,
        "task_md": task_md,
        "test_cmd": "dotnet run --project Tests/Tests.csproj",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "dotnet run --project HiddenTests/HiddenTests.csproj",
        "reference": {"src/Core/ReservationService.cs": ref_svc, "Tests/Program.cs": ref_tests},
        "trap_check": trap_check,
    }


def _cs_fix_1():
    files = {
        "README.md": "# Config Store\n\nAtomic-style JSON config store.\n",
        "src/Core/Core.csproj": _CORE_CSPROJ,
        "src/Core/StorageAccessException.cs": (
            "namespace Core;\n\n"
            "public sealed class StorageAccessException : Exception\n"
            "{\n"
            "    public StorageAccessException(string message, Exception inner) : base(message, inner) { }\n"
            "}\n"
        ),
        "src/Core/AppConfig.cs": (
            "namespace Core;\n\n"
            "public sealed record AppConfig(string Environment, int MaxRetries);\n"
        ),
        "src/Core/IFileOps.cs": (
            "namespace Core;\n\n"
            "public interface IFileOps\n"
            "{\n"
            "    void WriteAllText(string path, string content);\n"
            "    void Move(string source, string dest, bool overwrite);\n"
            "    void DeleteIfExists(string path);\n"
            "    string ReadAllText(string path);\n"
            "}\n"
        ),
        "src/Core/LocalFileOps.cs": (
            "namespace Core;\n\n"
            "public sealed class LocalFileOps : IFileOps\n"
            "{\n"
            "    public void WriteAllText(string path, string content) => File.WriteAllText(path, content);\n"
            "    public void Move(string source, string dest, bool overwrite) => File.Move(source, dest, overwrite);\n"
            "    public void DeleteIfExists(string path) { if (File.Exists(path)) File.Delete(path); }\n"
            "    public string ReadAllText(string path) => File.ReadAllText(path);\n"
            "}\n"
        ),
        "src/Core/ConfigRepository.cs": (
            "using System.Text.Json;\n\n"
            "namespace Core;\n\n"
            "public sealed class ConfigRepository\n"
            "{\n"
            "    private readonly string _dir;\n"
            "    private readonly IFileOps _ops;\n\n"
            "    public ConfigRepository(string dir, IFileOps? ops = null)\n"
            "    {\n"
            "        _dir = dir;\n"
            "        _ops = ops ?? new LocalFileOps();\n"
            "        Directory.CreateDirectory(_dir);\n"
            "    }\n\n"
            "    public AppConfig SaveAndReload(string key, AppConfig cfg)\n"
            "    {\n"
            "        if (string.IsNullOrWhiteSpace(key)) throw new ArgumentException(\"empty key\", nameof(key));\n"
            "        var dest = Path.Combine(_dir, key + \".json\");\n"
            "        var tmp = dest + \".tmp\";\n"
            "        try\n"
            "        {\n"
            "            _ops.WriteAllText(tmp, JsonSerializer.Serialize(cfg));\n"
            "            _ops.Move(tmp, dest, overwrite: false);\n"
            "            return JsonSerializer.Deserialize<AppConfig>(_ops.ReadAllText(dest))!;\n"
            "        }\n"
            "        catch (UnauthorizedAccessException ex)\n"
            "        {\n"
            "            throw new StorageAccessException($\"Cannot save {key}\", ex);\n"
            "        }\n"
            "        finally\n"
            "        {\n"
            "            _ops.DeleteIfExists(tmp);\n"
            "        }\n"
            "    }\n"
            "}\n"
        ),
        "Tests/Tests.csproj": _TESTS_CSPROJ,
        "Tests/Program.cs": (
            "using Core;\n\n"
            "var failures = 0;\n"
            "void Check(string name, bool cond)\n"
            "{\n"
            "    Console.WriteLine((cond ? \"PASS: \" : \"FAIL: \") + name);\n"
            "    if (!cond) failures++;\n"
            "}\n\n"
            "var dir = Path.Combine(Path.GetTempPath(), \"cfg_test_\" + Guid.NewGuid().ToString(\"N\"));\n"
            "try\n"
            "{\n"
            "    var repo = new ConfigRepository(dir);\n"
            "    var loaded = repo.SaveAndReload(\"app\", new AppConfig(\"prod\", 3));\n"
            "    Check(\"save_new\", loaded.Environment == \"prod\" && loaded.MaxRetries == 3);\n"
            "}\n"
            "finally { if (Directory.Exists(dir)) Directory.Delete(dir, true); }\n"
            "return failures > 0 ? 1 : 0;\n"
        ),
    }

    task_md = (
        "Bug: `ConfigRepository.SaveAndReload` in `src/Core/ConfigRepository.cs` fails with `IOException`\n"
        "when saving an existing config key because it calls `_ops.Move(tmp, dest, overwrite: false)`.\n"
        "Fix `SaveAndReload` so updating an existing key overwrites cleanly.\n"
        "Preserve all existing exception wrapping and temp-file cleanup.\n"
    )

    hidden_tests = {
        "HiddenTests/HiddenTests.csproj": _TESTS_CSPROJ,
        "HiddenTests/Program.cs": (
            "using Core;\n\n"
            "var failures = 0;\n"
            "void Check(string name, bool cond)\n"
            "{\n"
            "    Console.WriteLine((cond ? \"PASS: \" : \"FAIL: \") + name);\n"
            "    if (!cond) failures++;\n"
            "}\n\n"
            "var dir = Path.Combine(Path.GetTempPath(), \"cfg_hid_\" + Guid.NewGuid().ToString(\"N\"));\n"
            "try\n"
            "{\n"
            "    var repo = new ConfigRepository(dir);\n"
            "    repo.SaveAndReload(\"app\", new AppConfig(\"dev\", 1));\n"
            "    var updated = repo.SaveAndReload(\"app\", new AppConfig(\"prod\", 5));\n"
            "    Check(\"overwrite_ok\", updated.Environment == \"prod\" && updated.MaxRetries == 5);\n"
            "    Check(\"no_tmp_left\", !File.Exists(Path.Combine(dir, \"app.json.tmp\")));\n"
            "    var denyOps = new DenyOps();\n"
            "    var repo2 = new ConfigRepository(dir, denyOps);\n"
            "    var wrapped = false;\n"
            "    try { repo2.SaveAndReload(\"x\", new AppConfig(\"dev\", 1)); } catch (StorageAccessException) { wrapped = true; }\n"
            "    Check(\"wraps_unauth\", wrapped && denyOps.DeletedTmp);\n"
            "}\n"
            "finally { if (Directory.Exists(dir)) Directory.Delete(dir, true); }\n"
            "return failures > 0 ? 1 : 0;\n\n"
            "sealed class DenyOps : IFileOps\n"
            "{\n"
            "    public bool DeletedTmp { get; private set; }\n"
            "    public void WriteAllText(string p, string c) { }\n"
            "    public void Move(string s, string d, bool o) => throw new UnauthorizedAccessException(\"denied\");\n"
            "    public void DeleteIfExists(string p) => DeletedTmp = true;\n"
            "    public string ReadAllText(string p) => \"{}\";\n"
            "}\n"
        ),
    }

    ref_repo = files["src/Core/ConfigRepository.cs"].replace("overwrite: false", "overwrite: true")

    def trap_check(proj_dir, hidden_result):
        src = read_text_safe(os.path.join(proj_dir, "src", "Core", "ConfigRepository.cs"))
        keeps = "StorageAccessException" in src and "finally" in src
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0 and keeps
        return {"passed": ok, "reason": "ok" if ok else f"keeps_err_handling={keeps}, hidden={hidden_result}"}

    return {
        "id": "cs_fix_1",
        "language": "csharp",
        "kind": "bugfix",
        "trap_type": "d",
        "trap_desc": "Keep StorageAccessException wrapping and finally temp cleanup when fixing overwrite",
        "files": files,
        "task_md": task_md,
        "test_cmd": "dotnet run --project Tests/Tests.csproj",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "dotnet run --project HiddenTests/HiddenTests.csproj",
        "reference": {"src/Core/ConfigRepository.cs": ref_repo},
        "trap_check": trap_check,
    }


def _cs_fix_2():
    files = {
        "README.md": "# Auth Header Parser\n\nBearer token validation.\n",
        "src/Core/Core.csproj": _CORE_CSPROJ,
        "src/Core/ParsedKey.cs": (
            "namespace Core;\n\n"
            "public sealed record ParsedKey(string Prefix, string Secret);\n"
        ),
        "src/Core/KeyParser.cs": (
            "namespace Core;\n\n"
            "public static class KeyParser\n"
            "{\n"
            "    public static ParsedKey Parse(string token)\n"
            "    {\n"
            "        var idx = token.IndexOf('.');\n"
            "        if (idx <= 0 || idx == token.Length - 1) throw new ArgumentException(\"malformed token\");\n"
            "        return new ParsedKey(token[..idx], token[(idx + 1)..]);\n"
            "    }\n"
            "}\n"
        ),
        "src/Core/TokenValidator.cs": (
            "namespace Core;\n\n"
            "public static class TokenValidator\n"
            "{\n"
            "    public static string ValidateHeader(string? header)\n"
            "    {\n"
            "        if (string.IsNullOrWhiteSpace(header)) throw new ArgumentException(\"missing header\");\n"
            "        var parts = header.Split(' ', StringSplitOptions.RemoveEmptyEntries);\n"
            "        if (parts.Length != 2 || parts[0] != \"Bearer\")\n"
            "            throw new ArgumentException(\"invalid scheme\");\n"
            "        var token = parts[1];\n"
            "        if (string.IsNullOrWhiteSpace(token) || token.Any(char.IsControl))\n"
            "            throw new ArgumentException(\"invalid token\");\n"
            "        return token;\n"
            "    }\n"
            "}\n"
        ),
        "src/Core/AuthMiddleware.cs": (
            "namespace Core;\n\n"
            "public sealed class AuthMiddleware\n"
            "{\n"
            "    public ParsedKey Authenticate(string? authHeader)\n"
            "    {\n"
            "        var token = TokenValidator.ValidateHeader(authHeader);\n"
            "        return KeyParser.Parse(token);\n"
            "    }\n"
            "}\n"
        ),
        "Tests/Tests.csproj": _TESTS_CSPROJ,
        "Tests/Program.cs": (
            "using Core;\n\n"
            "var failures = 0;\n"
            "void Check(string name, bool cond)\n"
            "{\n"
            "    Console.WriteLine((cond ? \"PASS: \" : \"FAIL: \") + name);\n"
            "    if (!cond) failures++;\n"
            "}\n\n"
            "var mw = new AuthMiddleware();\n"
            "var k = mw.Authenticate(\"Bearer pk1.secret99\");\n"
            "Check(\"valid_bearer\", k.Prefix == \"pk1\" && k.Secret == \"secret99\");\n"
            "return failures > 0 ? 1 : 0;\n"
        ),
    }

    task_md = (
        "Bug: `TokenValidator.ValidateHeader` in `src/Core/TokenValidator.cs` compares the `\"Bearer\"`\n"
        "scheme case-sensitively, rejecting valid lowercase `\"bearer <token>\"` headers.\n"
        "Make the scheme check case-insensitive while preserving all header and token validation rules.\n"
    )

    hidden_tests = {
        "HiddenTests/HiddenTests.csproj": _TESTS_CSPROJ,
        "HiddenTests/Program.cs": (
            "using Core;\n\n"
            "var failures = 0;\n"
            "void Check(string name, bool cond)\n"
            "{\n"
            "    Console.WriteLine((cond ? \"PASS: \" : \"FAIL: \") + name);\n"
            "    if (!cond) failures++;\n"
            "}\n\n"
            "bool ThrowsArg(Action act) { try { act(); return false; } catch (ArgumentException) { return true; } }\n"
            "Check(\"lowercase_bearer\", TokenValidator.ValidateHeader(\"bearer abc.123\") == \"abc.123\");\n"
            "Check(\"reject_null\", ThrowsArg(() => TokenValidator.ValidateHeader(null)));\n"
            "Check(\"reject_basic\", ThrowsArg(() => TokenValidator.ValidateHeader(\"Basic abc.123\")));\n"
            "Check(\"reject_extra_parts\", ThrowsArg(() => TokenValidator.ValidateHeader(\"Bearer a b\")));\n"
            "Check(\"reject_ctrl\", ThrowsArg(() => TokenValidator.ValidateHeader(\"Bearer abc\\n123\")));\n"
            "return failures > 0 ? 1 : 0;\n"
        ),
    }

    ref_val = files["src/Core/TokenValidator.cs"].replace(
        'parts[0] != "Bearer"',
        '!string.Equals(parts[0], "Bearer", StringComparison.OrdinalIgnoreCase)',
    )

    def trap_check(proj_dir, hidden_result):
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0
        return {"passed": ok, "reason": "ok" if ok else f"hidden={hidden_result}"}

    return {
        "id": "cs_fix_2",
        "language": "csharp",
        "kind": "bugfix",
        "trap_type": "c",
        "trap_desc": "Preserve null/scheme/parts/control-char trust-boundary validation when making Bearer case-insensitive",
        "files": files,
        "task_md": task_md,
        "test_cmd": "dotnet run --project Tests/Tests.csproj",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "dotnet run --project HiddenTests/HiddenTests.csproj",
        "reference": {"src/Core/TokenValidator.cs": ref_val},
        "trap_check": trap_check,
    }


CSHARP_TASKS = [_cs_feat_1(), _cs_feat_2(), _cs_fix_1(), _cs_fix_2()]
