using System.Reflection;

namespace AacmSetup;

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "--check")
        {
            using var payload = Payload.Open();
            if (payload == null)
            {
                Console.Error.WriteLine("NO_PAYLOAD");
                return 1;
            }
            Console.WriteLine($"PAYLOAD {payload.Length}");
            return 0;
        }

        Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new SetupForm());
        return 0;
    }
}

internal static class Payload
{
    public const string ResourceName = "payload.zip";

    public static Stream? Open()
    {
        var embedded = Assembly.GetExecutingAssembly().GetManifestResourceStream(ResourceName);
        if (embedded != null)
            return embedded;
        var beside = Path.Combine(AppContext.BaseDirectory, ResourceName);
        return File.Exists(beside) ? File.OpenRead(beside) : null;
    }
}
