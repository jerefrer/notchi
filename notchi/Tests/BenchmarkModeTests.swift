import XCTest
@testable import notchi

@MainActor
final class BenchmarkModeTests: XCTestCase {
    func testScenarioIsNilWithoutTheLaunchArgument() {
        XCTAssertNil(BenchmarkMode.scenario(from: [:]))
    }

    func testScenarioPinsTheNamedTask() {
        XCTAssertEqual(BenchmarkMode.scenario(from: ["NotchiBenchState": "working"]), .session(.working))
    }

    func testScenarioNoneMeansNoSession() {
        XCTAssertEqual(BenchmarkMode.scenario(from: ["NotchiBenchState": "none"]), .noSession)
    }

    func testScenarioIgnoresUnknownStates() {
        XCTAssertNil(BenchmarkMode.scenario(from: ["NotchiBenchState": "dancing"]))
    }
}
