// Compile with NativeProbePolicy.cs in a separate temporary output directory.
// No Unity API, simulated editor or rendered evidence is involved.
using System;
using System.Linq;
using Bridge;

public static class ProbePolicyTests
{
    static int assertions;
    static void Check(bool ok, string message)
    {
        if (!ok) throw new Exception(message);
        ++assertions;
    }
    static void Reject(bool[] active, int[][] links, string label)
    {
        try { NativeProbePolicy.Roots(active, links); }
        catch (InvalidOperationException) { ++assertions; return; }
        throw new Exception(label);
    }
    public static void Main()
    {
        var empty = new int[0];
        var pair = new[] { true, true };
        var none = new[] { empty, empty };
        Check(NativeProbePolicy.Roots(pair, none).SequenceEqual(new[] {0, 1}), "Independent systems");
        Check(NativeProbePolicy.Roots(new[] {true, false}, none).SequenceEqual(new[] {0}), "Inactive sibling");
        Check(NativeProbePolicy.Roots(new[] {false, false}, none).Length == 0, "No active clocks");
        Check(NativeProbePolicy.Roots(pair, new[] {empty, new[] {0}}).SequenceEqual(new[] {1}), "Reverse order");
        Check(NativeProbePolicy.Roots(pair, new[] {new[] {1, 1}, empty}).SequenceEqual(new[] {0}), "Two event types");
        var active = new[] {true, true, true, true};
        Check(NativeProbePolicy.Roots(active, new[] {new[] {1}, new[] {2}, empty, empty})
              .SequenceEqual(new[] {0, 3}), "Nested event system");
        Check(NativeProbePolicy.SimulationRoots(pair, none, new[] {0, 1}).SequenceEqual(new[] {0, 1}), "Two sibling clocks");
        Check(NativeProbePolicy.SimulationRoots(pair, none, new[] {0, 0}).SequenceEqual(new[] {0}), "No nested restart");
        var death = new[] {new[] {1}, empty};
        Check(NativeProbePolicy.SimulationRoots(pair, death, new[] {0, 0}).SequenceEqual(new[] {0}), "Death child follows parent");
        Check(NativeProbePolicy.SimulationRoots(active, new[] {new[] {1}, new[] {2}, empty, empty}, new[] {0, 0, 0, 3})
              .SequenceEqual(new[] {0, 3}), "Event tree and independent sibling");
        try { NativeProbePolicy.SimulationRoots(pair, death, new[] {0, 1}); throw new Exception("Cross-tree child"); }
        catch (InvalidOperationException) { ++assertions; }
        try { NativeProbePolicy.SimulationRoots(pair, none, new[] {1, 0}); throw new Exception("Invalid hierarchy"); }
        catch (InvalidOperationException) { ++assertions; }
        Reject(active, new[] {new[] {1}, empty, new[] {1}, empty}, "Shared child");
        Reject(active, new[] {new[] {1}, new[] {0}, empty, empty}, "Cycle with another visible root");
        Reject(pair, new[] {new[] {0}, empty}, "Self-cycle");
        Reject(pair, new[] {empty, new[] {-1}}, "Missing emitter");
        Reject(pair, new[] {new[] {2}, empty}, "Invalid index");
        Reject(new[] {true, false}, new[] {new[] {1}, empty}, "Inactive child");
        Reject(new[] {false, true}, new[] {new[] {1}, empty}, "Inactive parent");
        Reject(pair, new[] {empty}, "Bad input size");
        Check(!NativeProbePolicy.Contributes(250, 240, 205, 250, 240, 205, 30), "Static bright backdrop");
        Check(!NativeProbePolicy.Contributes(0, 0, 0, 0, 0, 0, 30), "Black");
        Check(!NativeProbePolicy.Contributes(30, 30, 30, 0, 0, 0, 30), "Noise threshold");
        Check(NativeProbePolicy.Contributes(31, 12, 29, 0, 0, 0, 30), "Red light");
        Check(NativeProbePolicy.Contributes(0, 124, 0, 0, 91, 0, 30), "Light on background");
        Check(NativeProbePolicy.Status(1, 0, 90, false) == "INVALID", "Bad shader");
        Check(NativeProbePolicy.Status(0, 1, 90, false) == "INVALID", "Missing dependency");
        Check(NativeProbePolicy.Status(0, 0, 0, false) == "NO_VISIBLE_SAMPLE", "Invisible");
        Check(NativeProbePolicy.Status(0, 0, 49, false) == "NO_VISIBLE_SAMPLE", "Below minimum");
        Check(NativeProbePolicy.Status(0, 0, 50, false) == "OK", "Minimum");
        Check(NativeProbePolicy.Status(0, 0, 500, true) == "MISSING_REQUIRED_SAMPLE", "Hidden required frame");
        Console.WriteLine("Passed {0} offline policy assertions. Unity not executed.", assertions);
    }
}
