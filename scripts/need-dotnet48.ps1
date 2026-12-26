# Stops when .NET Framework 4.8 is missing: its C# compiler builds the agent's Windows driver and the screen stream.
$key = "HKLM:\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full"
# 528040 is the lowest release number of 4.8.
if ((Get-ItemProperty $key -ErrorAction SilentlyContinue).Release -lt 528040) {
  throw "openSkydive needs .NET Framework 4.8. Install it from https://dotnet.microsoft.com/download/dotnet-framework/net48"
}
