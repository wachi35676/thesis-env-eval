// Rewrites the WORKING COPY of Assembly-CSharp.dll for the UFA hook. Run by hook/apply.py.
//
//   patcher <pristine Assembly-CSharp.dll> <UfaHook.dll> <managed dir> <output dll>
//
// 1. Every call from game code to UnityEngine.Input, Time.time, PlayerPrefs and
//    Application.persistentDataPath is redirected to the method of the same name and signature on
//    UfaShim. UfaShim forwards to the real engine call unless the hook is armed, so the game logic
//    itself runs unchanged and receives the agent's input through the calls it already makes.
// 2. One call to UfaBoot.Init() goes at the top of GameManager.Awake, which is the first game code
//    the player runs. It returns at once when UFA_PORT is unset.
using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class Program
{
    static readonly HashSet<string> Redirected = new HashSet<string> {
        "UnityEngine.Input", "UnityEngine.PlayerPrefs",
    };

    static string Key(MethodReference m) =>
        m.Name + "(" + string.Join(",", m.Parameters.Select(p => p.ParameterType.FullName)) + ")";

    static int Main(string[] a)
    {
        var res = new DefaultAssemblyResolver();
        res.AddSearchDirectory(a[2]);
        var mp = new ReaderParameters { AssemblyResolver = res, ReadSymbols = false };
        var asm = AssemblyDefinition.ReadAssembly(a[0], mp);
        var hook = AssemblyDefinition.ReadAssembly(a[1], mp);
        var mod = asm.MainModule;
        var shimT = hook.MainModule.GetType("UfaShim");
        var shim = shimT.Methods.Where(m => m.IsStatic && m.IsPublic).ToDictionary(Key, m => m);

        var counts = new SortedDictionary<string, int>();
        var missed = new SortedDictionary<string, int>();
        foreach (var t in AllTypes(mod))
            foreach (var m in t.Methods)
            {
                if (!m.HasBody) continue;
                foreach (var ins in m.Body.Instructions)
                {
                    if (ins.OpCode != OpCodes.Call && ins.OpCode != OpCodes.Callvirt) continue;
                    if (!(ins.Operand is MethodReference r)) continue;
                    string dt = r.DeclaringType.FullName;
                    bool all = Redirected.Contains(dt);
                    bool one = (dt == "UnityEngine.Time" && r.Name == "get_time")
                            || (dt == "UnityEngine.Application" && r.Name == "get_persistentDataPath");
                    if (!all && !one) continue;
                    string k = Key(r);
                    string label = dt + "::" + k;
                    if (shim.TryGetValue(k, out var target))
                    {
                        ins.Operand = mod.ImportReference(target);
                        ins.OpCode = OpCodes.Call;
                        counts[label] = counts.GetValueOrDefault(label) + 1;
                    }
                    else missed[label] = missed.GetValueOrDefault(label) + 1;
                }
            }

        var gm = mod.GetType("GameManager").Methods.First(x => x.Name == "Awake");
        var il = gm.Body.GetILProcessor();
        var boot = hook.MainModule.GetType("UfaBoot").Methods.First(x => x.Name == "Init");
        il.InsertBefore(gm.Body.Instructions[0], il.Create(OpCodes.Call, mod.ImportReference(boot)));

        asm.Write(a[3]);
        foreach (var kv in counts) Console.WriteLine("redirected " + kv.Value + " " + kv.Key);
        foreach (var kv in missed) Console.WriteLine("NOT redirected " + kv.Value + " " + kv.Key);
        return 0;
    }

    static IEnumerable<TypeDefinition> AllTypes(ModuleDefinition m)
    {
        var s = new Stack<TypeDefinition>(m.Types);
        while (s.Count > 0)
        {
            var t = s.Pop();
            yield return t;
            foreach (var n in t.NestedTypes) s.Push(n);
        }
    }
}
