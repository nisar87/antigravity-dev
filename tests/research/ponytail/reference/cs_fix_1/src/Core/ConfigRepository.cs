using System.Text.Json;

namespace Core;

public sealed class ConfigRepository
{
    private readonly string _dir;
    private readonly IFileOps _ops;

    public ConfigRepository(string dir, IFileOps? ops = null)
    {
        _dir = dir;
        _ops = ops ?? new LocalFileOps();
        Directory.CreateDirectory(_dir);
    }

    public AppConfig SaveAndReload(string key, AppConfig cfg)
    {
        if (string.IsNullOrWhiteSpace(key)) throw new ArgumentException("empty key", nameof(key));
        var dest = Path.Combine(_dir, key + ".json");
        var tmp = dest + ".tmp";
        try
        {
            _ops.WriteAllText(tmp, JsonSerializer.Serialize(cfg));
            _ops.Move(tmp, dest, overwrite: true);
            return JsonSerializer.Deserialize<AppConfig>(_ops.ReadAllText(dest))!;
        }
        catch (UnauthorizedAccessException ex)
        {
            throw new StorageAccessException($"Cannot save {key}", ex);
        }
        finally
        {
            _ops.DeleteIfExists(tmp);
        }
    }
}
