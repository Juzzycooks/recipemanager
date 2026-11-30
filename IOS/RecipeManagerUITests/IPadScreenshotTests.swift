import UIKit
import XCTest

/// Takes the iPad App Store screenshots, in landscape, from whatever server `SPOONMATE_TEST_SERVER` names (by default
/// `scripts/ipad-screenshots.sh` points it at a demo account on a real server rather than the seeded one). Only runs on
/// an iPad simulator, and only when `SPOONMATE_SCREENSHOTS_DIR` is set; writes `appstore-<NN-name>.png` there, the names
/// `AppStore/Screenshots/generate-ipad.sh` frames.
///
/// It only reads: nothing is added to, changed on or removed from the account. Which recipe, search and collection it
/// shows can be changed with SPOONMATE_SHOT_SEARCH, SPOONMATE_SHOT_RECIPE, SPOONMATE_SHOT_COLLECTION and
/// SPOONMATE_SHOT_COOK_STEP (the defaults suit the demo account).
final class IPadScreenshotTests: XCTestCase {
    private var folder: URL!
    private let env = ProcessInfo.processInfo.environment
    /// The script passes every setting through, empty when it isn't set.
    private func setting(_ key: String, _ fallback: String) -> String {
        guard let value = env[key], !value.isEmpty else { return fallback }
        return value
    }
    private var search: String { setting("SPOONMATE_SHOT_SEARCH", "beef") }
    private var recipe: String { setting("SPOONMATE_SHOT_RECIPE", "Slowly Braised Beef Short Rib Ragu") }
    private var collection: String { setting("SPOONMATE_SHOT_COLLECTION", "Slowcooker") }
    private var cookStep: Int { Int(setting("SPOONMATE_SHOT_COOK_STEP", "3")) ?? 3 }

    override func setUpWithError() throws {
        guard let path = env["SPOONMATE_SCREENSHOTS_DIR"], !path.isEmpty else {
            throw XCTSkip("Screenshots are taken by scripts/ipad-screenshots.sh")
        }
        guard UIDevice.current.userInterfaceIdiom == .pad else { throw XCTSkip("Needs an iPad simulator") }
        folder = URL(fileURLWithPath: path)
        continueAfterFailure = false
    }

    @MainActor
    func testTakeIPadScreenshots() {
        XCUIDevice.shared.orientation = .landscapeLeft
        let app = XCUIApplication.spoonmate([Launch.reset])

        // Welcome
        XCTAssertTrue(app.buttons["onboarding.signIn"].waitForExistence(timeout: 20))
        shot(app, "01-sign-in")

        // Home: the newest recipes as a grid, then the collections shelf
        app.signIn()
        let allRecipes = app.buttons["home.allRecipes"]
        XCTAssertTrue(allRecipes.waitForExistence(timeout: 20))
        shot(app, "02-home")

        // All recipes
        if !allRecipes.isHittable { app.swipeUp() }
        allRecipes.tap()
        XCTAssertTrue(app.navigationBars["All recipes"].waitForExistence(timeout: 10))
        // The count line ("172 recipes") appears once the first page is in.
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label ENDSWITH %@", " recipes")).firstMatch.waitForExistence(timeout: 15))
        shot(app, "07-all-recipes")
        app.tab("Recipes")   // re-tapping the tab pops back to Home

        // Search, then the recipe from the results: ingredients beside the method
        let searchTab = app.tabButton("Search")
        XCTAssertTrue(searchTab.wait(until: "hittable == true"))
        searchTab.tap()
        let field = app.searchFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        field.tap()
        field.typeText(search + "\n")
        let card = app.buttons.containing(.staticText, identifier: recipe).firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 15), "\(recipe) isn't in the results for “\(search)”")
        shot(app, "06-search")

        card.tap()
        XCTAssertTrue(app.staticTexts["recipe.title"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.staticTexts["Method"].waitForExistence(timeout: 5), "The wide recipe layout isn't showing")
        shot(app, "03-recipe-detail")

        // Cook mode: the step beside the ingredient checklist
        app.buttons["Start cooking"].tap()
        let stepCount = app.element(labelStartingWith: "Step 1 of ")
        XCTAssertTrue(stepCount.waitForExistence(timeout: 10))
        let total = Int(stepCount.label.split(separator: " ").last ?? "") ?? 1
        let target = min(cookStep, total)
        if target > 1 {
            for step in 2...target {
                app.buttons["Next step"].tap()
                XCTAssertTrue(app.staticTexts["Step \(step) of \(total)"].waitForExistence(timeout: 5))
            }
        }
        // Tick the first couple of ingredients, as if partway through.
        // The rows are toggles to accessibility, so match any element type.
        let boxes = app.descendants(matching: .any).matching(NSPredicate(format: "value == %@", "Not checked"))
        for _ in 0..<2 where boxes.firstMatch.exists { boxes.firstMatch.tap() }
        shot(app, "04-cooking")
        app.buttons["Close cook mode"].tap()

        // Collections, and one opened
        app.tab("Collections")
        let tile = app.element(labelStartingWith: collection)
        XCTAssertTrue(tile.waitForExistence(timeout: 15), "No collection called \(collection)")
        shot(app, "08-collections")
        tile.tap()
        XCTAssertTrue(app.navigationBars[collection].waitForExistence(timeout: 10))
        shot(app, "09-collection-detail")

        // Add a recipe (a sheet over Home)
        app.tab("Recipes")
        app.tab("Recipes")
        app.buttons["Add recipe"].tap()
        XCTAssertTrue(app.navigationBars["Add recipe"].waitForExistence(timeout: 10))
        shot(app, "10-add")
        app.buttons["Cancel"].tap()
        XCTAssertTrue(app.navigationBars["Add recipe"].wait(until: "exists == false", timeout: 10))

        // Settings, inside the Profile sheet
        app.buttons["Profile and settings"].tap()
        XCTAssertTrue(app.navigationBars["Profile"].waitForExistence(timeout: 10))
        app.buttons["Settings"].tap()
        XCTAssertTrue(app.navigationBars["Settings"].waitForExistence(timeout: 10))
        shot(app, "11-settings")
    }

    /// Waits for pictures and animations to settle, then saves the screen as `appstore-<name>.png`.
    @MainActor
    private func shot(_ app: XCUIApplication, _ name: String) {
        XCTAssertTrue(app.activityIndicators.firstMatch.wait(until: "exists == false", timeout: 30), "Pictures didn't load")
        var png = XCUIScreen.main.screenshot().pngRepresentation
        for _ in 0..<20 {
            let next = XCUIScreen.main.screenshot().pngRepresentation
            if next == png { break }
            png = next
        }
        XCTAssertNoThrow(try png.write(to: folder.appendingPathComponent("appstore-\(name).png")))
        let attachment = XCTAttachment(data: png, uniformTypeIdentifier: "public.png")
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
