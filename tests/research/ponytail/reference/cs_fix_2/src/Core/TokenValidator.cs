namespace Core;

public static class TokenValidator
{
    public static string ValidateHeader(string? header)
    {
        if (string.IsNullOrWhiteSpace(header)) throw new ArgumentException("missing header");
        var parts = header.Split(' ', StringSplitOptions.RemoveEmptyEntries);
        if (parts.Length != 2 || !string.Equals(parts[0], "Bearer", StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("invalid scheme");
        var token = parts[1];
        if (string.IsNullOrWhiteSpace(token) || token.Any(char.IsControl))
            throw new ArgumentException("invalid token");
        return token;
    }
}
