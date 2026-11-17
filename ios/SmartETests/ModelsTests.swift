import XCTest
@testable import SmartE

/// The app must read what the backend really sends (fixtures saved from a running backend).
final class ModelsTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle(for: Self.self).url(forResource: name, withExtension: "json"))
        return try Data(contentsOf: url)
    }

    func testDemoStateDecodes() throws {
        let s = try JSONDecoder().decode(DemoState.self, from: fixture("demo_state"))
        XCTAssertEqual(Set(s.scenarios.map(\.id)), ["sunny", "cloudy"])
        XCTAssertTrue(s.frame.isRunning)
        XCTAssertNotNil(s.frame.flows)
        XCTAssertNotNil(s.frame.light)
    }

    func testTodayDecodesAndSpeaksNoKW() throws {
        let t = try JSONDecoder().decode(Today.self, from: fixture("today_de"))
        XCTAssertTrue(t.ready)
        XCTAssertFalse((t.headline ?? "").isEmpty)
        for i in (t.items ?? []) + (t.info ?? []) {
            XCTAssertFalse((i.title + i.subtitle).contains("kW"), i.title)
        }
    }

    func testWeekAndSavingsDecode() throws {
        XCTAssertTrue(try JSONDecoder().decode(Week.self, from: fixture("week")).ready)
        XCTAssertTrue(try JSONDecoder().decode(Savings.self, from: fixture("savings")).ready)
    }

    func testIdleFrameDecodes() throws {
        let json = #"{"state":"idle","board":"simulated","scenarios":[{"id":"sunny","title":"Sunny","subtitle":"x"}]}"#
        let f = try JSONDecoder().decode(LiveFrame.self, from: Data(json.utf8))
        XCTAssertFalse(f.isRunning)
        XCTAssertEqual(f.scenarios?.count, 1)
    }

    func testStoryReadsAsASentence() throws {
        let json = #"""
        {"type":"story","story":{"id":"1","t":"2026-06-20T12:00+02:00","kind":"machine_start","caption":"ENOUGH SUN ► THE WASHER STARTS",
         "detail":"d","severity":"story","cause":{"kind":"sun","label":"ENOUGH SUN","value":"4.5 kW"},
         "effect":{"kind":"washer","label":"THE WASHER STARTS","value":"done 13:30"},"push":null,"phone_screen":"Today·Now"}}
        """#
        let m = try JSONDecoder().decode(StreamMessage.self, from: Data(json.utf8))
        XCTAssertEqual(m.story?.sentence, "Enough sun → the washer starts")
        XCTAssertEqual(m.story?.hhmm, "12:00")
    }

    @MainActor
    func testDeepLinksPickTheTab() {
        let store = AppStore()
        store.open(URL(string: "smarte://week")!)
        XCTAssertEqual(store.tab, .week)
        store.open(URL(string: "smarte://today/dryer")!)
        XCTAssertEqual(store.tab, .today)
        XCTAssertEqual(store.highlightItem, "job-dryer")
    }
}
