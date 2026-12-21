// Pure scheduling and diagnostic rules. This file does not require the Unity runtime.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text.RegularExpressions;

namespace Bridge
{
    internal static class NativeProbePolicy
    {
        internal const int MinimumPixels = 50;

        // All arrays are indexed by the instance's stable component traversal order.
        // A sub-emitter is advanced by the parent event, never by a second local clock.
        internal static int[] Roots(bool[] active, int[][] children)
        {
            int n = active.Length;
            if (n == 0 || n != children.Length) throw new InvalidOperationException("Invalid emitter set");
            var owner = new int[n]; // zero denotes no owner; store parent index plus one
            var edges = new List<int>[n];
            int expected = 0;
            for (int i = 0; i < n; ++i)
            {
                if (!active[i])
                {
                    foreach (int j in children[i])
                        if (j >= 0 && j < n && active[j])
                            throw new InvalidOperationException("Active sub-emitter with inactive owner");
                    continue;
                }
                ++expected;
                edges[i] = new List<int>();
                foreach (int j in children[i])
                {
                    if (j < 0 || j >= n || !active[j])
                        throw new InvalidOperationException("Unbound or inactive sub-emitter");
                    if (owner[j] == i + 1) continue; // distinct events to the same child
                    if (owner[j] != 0) throw new InvalidOperationException("Shared sub-emitter requires host replay");
                    owner[j] = i + 1;
                    edges[i].Add(j);
                }
            }
            var roots = new List<int>();
            for (int i = 0; i < n; ++i)
                if (active[i] && owner[i] == 0) roots.Add(i);
            var queue = new Queue<int>(roots);
            int visited = 0;
            while (queue.Count != 0)
            {
                int i = queue.Dequeue();
                ++visited;
                foreach (int j in edges[i]) queue.Enqueue(j);
            }
            if (visited != expected) throw new InvalidOperationException("Cyclic sub-emitter graph");
            return roots.ToArray();
        }

        // Simulate(withChildren: true) traverses the transform hierarchy as well as
        // event targets. An independent nested system is already covered by the
        // outer clock. An event crossing two clocks cannot be replayed safely.
        internal static int[] SimulationRoots(bool[] active, int[][] links, int[] top)
        {
            var independent = Roots(active, links);
            if (top.Length != active.Length) throw new InvalidOperationException("Invalid hierarchy");
            var clocks = new List<int>();
            foreach (int i in independent)
                if (top[i] == i) clocks.Add(i);
            var scheduled = new HashSet<int>(clocks);
            for (int i = 0; i < active.Length; ++i)
            {
                if (!active[i]) continue;
                if (!scheduled.Contains(top[i])) throw new InvalidOperationException("Missing simulation root");
                foreach (int child in links[i])
                    if (top[i] != top[child]) throw new InvalidOperationException("Sub-emitter crosses simulation roots");
            }
            return clocks.ToArray();
        }

        // Preserve document order even when hierarchy traversal and renderer order differ.
        internal static long[] SystemIds(string prefab)
        {
            var ids = new List<long>();
            var seen = new HashSet<long>();
            foreach (Match match in Regex.Matches(prefab, @"(?m)^--- !u!198 &(-?[0-9]+)[ \t]*\r?\nParticleSystem:"))
            {
                long id = long.Parse(match.Groups[1].Value, CultureInfo.InvariantCulture);
                if (id == 0 || !seen.Add(id)) throw new InvalidOperationException("Invalid particle file ID");
                ids.Add(id);
            }
            if (ids.Count == 0) throw new InvalidOperationException("Force Text ParticleSystem documents required");
            return ids.ToArray();
        }

        // Keep extrema directly. A round-trip through Bounds center and size can lose a bit.
        internal sealed class Centers
        {
            readonly float[] limits = new float[6];
            bool populated;
            internal void Add(float x, float y, float unityZ)
            {
                Include(0, x);
                Include(1, y);
                Include(2, -unityZ);
                populated = true;
            }
            void Include(int axis, float value)
            {
                if (float.IsNaN(value) || float.IsInfinity(value)) throw new InvalidOperationException("Invalid center");
                if (!populated || value < limits[axis]) limits[axis] = value;
                if (!populated || value > limits[axis+3]) limits[axis+3] = value;
            }
            internal string Json()
            {
                if (!populated) return "null";
                return "[" + string.Join(",", Array.ConvertAll(limits, x => x.ToString("R", CultureInfo.InvariantCulture))) + "]";
            }
        }

        internal static bool Contributes(int r, int g, int b, int baseR, int baseG, int baseB, int threshold)
        {
            return r - baseR > threshold || g - baseG > threshold || b - baseB > threshold;
        }

        internal static string Status(int invalid, int missing, int peak, bool requiredMissing)
        {
            if (invalid != 0 || missing != 0) return "INVALID";
            if (peak < MinimumPixels) return "NO_VISIBLE_SAMPLE";
            return requiredMissing ? "MISSING_REQUIRED_SAMPLE" : "OK";
        }
    }
}
