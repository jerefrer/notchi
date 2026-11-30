#if DEBUG || NOTCHI_BENCH
import Foundation

/// Benchmark-only launch mode that pins the notch in one animation state, so its rendering
/// cost can be measured reproducibly (see `scripts/perf/`).
///
/// Launch with `-NotchiBenchState <idle|working|sleeping|waiting|compacting|none>`. It is read
/// from the launch arguments only, never from persisted defaults. In this mode notchi starts no
/// hooks, socket, usage polling, updater or global shortcut: the panel shows one fake Claude
/// session frozen in the given task, or no session at all for `none`. `-NotchiBenchHover YES` or
/// `-NotchiBenchExpanded YES` additionally pin the collapsed hover state or the open panel.
///
/// Compiled into Debug builds, and into Release only when `NOTCHI_BENCH` is passed as an
/// active compilation condition, as `scripts/perf/build-bench.sh` does. Shipping builds lack it.
enum BenchmarkMode {
    enum Scenario: Equatable {
        case noSession
        case session(NotchiTask)
    }

    static let argumentKey = "NotchiBenchState"

    static var scenario: Scenario? {
        scenario(from: UserDefaults.standard.volatileDomain(forName: UserDefaults.argumentDomain))
    }

    /// `-NotchiBenchHover YES` shows the collapsed hover state; `-NotchiBenchExpanded YES` opens the panel.
    static var forcesHover: Bool { flag("NotchiBenchHover") }
    static var forcesExpanded: Bool { flag("NotchiBenchExpanded") }

    private static func flag(_ key: String) -> Bool {
        let value = UserDefaults.standard.volatileDomain(forName: UserDefaults.argumentDomain)[key] as? String
        return value == "YES" || value == "1"
    }

    static func scenario(from arguments: [String: Any]) -> Scenario? {
        guard let raw = arguments[argumentKey] as? String else { return nil }
        if raw == "none" { return .noSession }
        return NotchiTask(rawValue: raw).map(Scenario.session)
    }
}
#endif
