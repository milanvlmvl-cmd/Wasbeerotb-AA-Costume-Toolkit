namespace AAEmu.Commons.Exceptions;

/// <summary>Stand-in for the one exception type AAPak raises. The rest of AAEmu.Commons is not required.</summary>
public class GameException : Exception
{
    public GameException(string message) : base(message) { }
}
