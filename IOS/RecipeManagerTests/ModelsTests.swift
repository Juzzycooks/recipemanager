import Foundation
import Testing
@testable import RecipeManager

/// Decodes payloads shaped exactly like /api/v1 responses (see API.md).
struct ModelsTests {
    @Test func decodesRecipeDetailAndPythonDates() throws {
        let json = """
        {"id":7,"title":"Soup","description":"","prep_time":"10 min","cook_time":"","servings":"4",
         "image_url":"/admin/uploads/a.jpg","thumb_url":"","categories":[{"id":1,"name":"Dinner"}],
         "is_favorite":true,"avg_rating":4.5,"rating_count":2,"author":{"id":1,"username":"cook"},
         "created_at":"2026-10-01T09:30:00.123456+00:00","updated_at":null,
         "ingredients":"# Base\\n1 onion","instructions":"Boil.","notes":"","source_url":"",
         "ingredient_sections":[{"heading":"Base","lines":["1 onion"]}],
         "instruction_sections":[{"heading":null,"lines":["Boil."]}],
         "share_url":null,"my_rating":null,"made_count":0,"last_made":null,
         "nutrition":{"kcal":300,"protein":5.5,"fat":2.0,"carbs":40.0,"matched":1,"total_lines":1,"servings":4,
                      "per_serving":{"kcal":75,"protein":1.4,"fat":0.5,"carbs":10.0}},
         "collections":[],"comments":[{"id":3,"text":"Yum","created_at":"2026-10-01T09:30:00+00:00","user":{"id":1,"username":"cook"},"can_delete":true}],
         "can_edit":true}
        """
        let recipe = try APIClient.decoder.decode(RecipeDetail.self, from: Data(json.utf8))
        #expect(recipe.title == "Soup")
        #expect(recipe.steps == ["Boil."])
        #expect(recipe.timeSummary == ["Prep 10 min", "Serves 4"])
        #expect(recipe.nutrition?.perServing?.kcal == 75)
        #expect(recipe.comments.first?.createdAt != nil)
    }

    @Test func decodesShoppingAndPlan() throws {
        let shopping = """
        {"store":{"name":"Woolworths","search_url":"https://x/?q={q}"},"aisle_order":["Produce","Other"],
         "items":[{"id":1,"name":"2 onions","checked":false,"recipe_id":null,"aisle":"Produce","store_url":null,"created_at":"2026-10-01T09:30:00+00:00"}]}
        """
        let list = try APIClient.decoder.decode(ShoppingList.self, from: Data(shopping.utf8))
        #expect(list.items.first?.aisle == "Produce")

        let plan = """
        {"from":"2026-09-28","to":"2026-10-04","share_url":null,"entries":[{"id":1,"date":"2026-09-30","meal_type":"dinner","sort_order":0,
         "recipe":{"id":7,"title":"Soup","description":"","prep_time":"","cook_time":"","servings":"","image_url":"","thumb_url":""}}]}
        """
        let week = try APIClient.decoder.decode(PlanWeek.self, from: Data(plan.utf8))
        #expect(week.entries.first?.mealType == .dinner)
    }

    @Test func normalisesServerAddresses() {
        #expect(Session.normalise(server: "recipes.example.com/")?.absoluteString == "https://recipes.example.com")
        #expect(Session.normalise(server: "http://192.168.1.5:5000")?.absoluteString == "http://192.168.1.5:5000")
        #expect(Session.normalise(server: "  ") == nil)
    }

    @Test func dayStringsRoundTrip() {
        let date = Date.fromAPIDay("2026-10-01")
        #expect(date?.apiDay == "2026-10-01")
    }
}

private final class BundleToken {}

/// Real responses captured from a running server (regenerate when API.md changes).
struct ServerFixtureTests {
    private func load<T: Decodable>(_ name: String, as type: T.Type = T.self) throws -> T {
        let url = try #require(Bundle(for: BundleToken.self).url(forResource: name, withExtension: "json"))
        return try APIClient.decoder.decode(T.self, from: Data(contentsOf: url))
    }

    @Test func recipeDetail() throws {
        let r: RecipeDetail = try load("recipe_detail")
        #expect(r.title == "Shish Barak")
        #expect(r.ingredientSections.map(\.heading) == ["Dumplings", "Sauce"])
        #expect(r.steps.count == 4)
        #expect(r.isFavorite && r.myRating == 4 && r.madeCount == 1)
        #expect(r.comments.first?.createdAt != nil)
        #expect(r.categories.first?.name == "Dinner")
    }

    @Test func recipePage() throws {
        let page: Page<RecipeSummary> = try load("recipe_page")
        #expect(page.total == 2 && page.items.count == 2)
    }

    @Test func shopping() throws {
        let list: ShoppingList = try load("shopping")
        #expect(!list.items.isEmpty)
        #expect(list.aisleOrder.last == "Other")
    }

    @Test func mealplan() throws {
        let week: PlanWeek = try load("mealplan")
        #expect(week.entries.first?.mealType == .dinner)
        #expect(week.entries.first?.recipe.title == "Shish Barak")
    }

    @Test func shoppingItemsCarryRecipeTitle() throws {
        let list: ShoppingList = try load("shopping")
        #expect(list.items.contains { $0.recipeTitle == "Shish Barak" })
    }

    @Test func collections() throws {
        let detail: CollectionDetail = try load("collection_detail")
        #expect(detail.name == "Weeknight Dinners")
        #expect(detail.recipes.count == 1 && detail.manualRecipeIds == [detail.recipes[0].id])
        let list: ItemList<CollectionSummary> = try load("collections")
        #expect(list.items.first?.recipeCount == 1)
    }

    @Test func importPreview() throws {
        let preview: ImportPreview = try load("import_preview")
        #expect(preview.kind == "caption")
        #expect(preview.draft.title == "Garlic Bread")
        #expect(preview.draft.ingredients.contains("garlic"))
    }

    @Test func deviceTokens() throws {
        let tokens: ItemList<DeviceToken> = try load("tokens")
        #expect(tokens.items.contains { $0.current })
    }

    @Test func detectsTimerMinutes() {
        #expect(CookTimer.detectMinutes(in: "Cook for 1–2 minutes until fragrant.") == 1)
        #expect(CookTimer.detectMinutes(in: "Simmer 20 min.") == 20)
        #expect(CookTimer.detectMinutes(in: "Bake for 1 hour") == 60)
        #expect(CookTimer.detectMinutes(in: "Stir well.") == nil)
    }

    @MainActor @Test func themeChoiceIsSavedAndRestored() {
        let store = ThemeStore.shared
        let original = store.theme
        defer { store.theme = original }
        store.theme = .ocean
        #expect(UserDefaults.standard.string(forKey: AppTheme.storageKey) == "ocean")
        #expect(AppTheme.allCases.count == 5)
        #expect(Set(AppTheme.allCases.map(\.rawValue)).count == 5)
    }

    @Test func login() throws {
        let response: LoginResponse = try load("login")
        #expect(response.user.username == "chef")
    }
}

@Suite struct HTMLEntitiesTests {
    @Test func decodesCommonEntities() {
        #expect(HTMLEntities.decode("&quot;Besciamella&quot; that&#39;s it&nbsp;") == "\"Besciamella\" that's it ")
        #expect(HTMLEntities.decode("Salad &amp; Pasta &#x2013; &frac12; cup") == "Salad & Pasta – ½ cup")
        #expect(HTMLEntities.decode("Fish & chips; 5 > 3 &unknown; ok") == "Fish & chips; 5 > 3 &unknown; ok")
    }

    @Test func cleansResponsesAndLeavesPlainOnesAlone() throws {
        let plain = Data(#"{"title":"Soup","n":2.5}"#.utf8)
        #expect(HTMLEntities.clean(plain) == plain)
        let dirty = Data(#"{"title":"Mac &amp; Cheese","tags":["it&#39;s"],"n":3}"#.utf8)
        let obj = try #require(try JSONSerialization.jsonObject(with: HTMLEntities.clean(dirty)) as? [String: Any])
        #expect(obj["title"] as? String == "Mac & Cheese")
        #expect((obj["tags"] as? [String]) == ["it's"])
        #expect(obj["n"] as? Int == 3)
    }
}

struct UnitConversionTests {
    init() throws {
        // The server's copy (static/unit-ingredients.json), which the app normally fetches from /units.
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appending(path: "../../static/unit-ingredients.json")
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        UnitConversion.use(try decoder.decode(UnitIngredients.self, from: Data(contentsOf: file)), save: false)
    }

    private func metric(_ s: String) -> String { UnitConversion.convert(s, to: .metric) }
    private func us(_ s: String) -> String { UnitConversion.convert(s, to: .imperial) }

    @Test func weightsToMetric() {
        #expect(metric("1 lb chicken thighs") == "450 g chicken thighs")
        #expect(metric("2 lb potatoes") == "910 g potatoes")
        #expect(metric("4 oz cheddar, grated") == "110 g cheddar, grated")
        #expect(metric("5 lb beef") == "2.25 kg beef")
    }

    @Test func volumesToMetric() {
        #expect(metric("1 1/2 tbsp honey") == "1 1/2 tbsp honey")   // spoons stay spoons
        #expect(metric("1/2 tsp salt") == "1/2 tsp salt")
        #expect(us("15 ml soy sauce") == "1 tbsp soy sauce")
        #expect(metric("8 fl oz milk") == "240 ml milk")
        #expect(metric("8 oz milk") == "240 ml milk")
    }

    @Test func toImperial() {
        #expect(us("500 g flour") == "4 ¼ cups flour")   // US bakers measure flour in cups
        #expect(us("250 ml cream") == "1 cup cream")
        #expect(us("1 kg onions") == "2 ¼ lb onions")
    }

    @Test func cupsDependOnTheIngredient() {
        #expect(metric("½ cup nuts") == "65 g nuts")
        #expect(metric("1/2 cup chopped walnuts") == "60 g chopped walnuts")
        #expect(metric("1 cup rice") == "190 g rice")
        #expect(metric("2 cups plain flour") == "240 g plain flour")
        #expect(metric("1 cup light brown sugar") == "210 g light brown sugar")
        #expect(metric("½ cup peanut butter") == "140 g peanut butter")
        #expect(metric("1 cup buttermilk") == "240 ml buttermilk")
        #expect(metric("1 cup milk chocolate chips") == "170 g milk chocolate chips")
        #expect(metric("1 cup water, plus flour for dusting") == "240 ml water, plus flour for dusting")
        #expect(metric("1 cup frozen peas") == "1 cup frozen peas")
        #expect(metric("1 cup (150 g) frozen peas") == "150 g frozen peas")
        #expect(metric("Stir in 1 cup sugar, then 1 cup stock.") == "Stir in 200 g sugar, then 240 ml stock.")
        #expect(us("100 g walnuts") == "¾ cup walnuts")
        #expect(us("1 kg flour") == "8 ¼ cups flour")
        #expect(us("250 g butter") == "9 oz butter")   // butter stays a weight
        #expect(metric("8 oz boiling water") == "240 ml boiling water")
    }

    @Test func rangesAndFractionGlyphs() {
        #expect(metric("2-3 lb brisket") == "0.9–1.35 kg brisket")
        #expect(metric("½ cup oil") == "120 ml oil")
    }

    @Test func prefersTheFigureTheRecipeAlreadyGives() {
        #expect(metric("1 lb (450 g) flour") == "450 g flour")
        #expect(us("450 g (1 lb) flour") == "1 lb flour")
    }

    @Test func temperatures() {
        #expect(metric("Bake at 350°F for 20 minutes.") == "Bake at 175°C for 20 minutes.")
        #expect(metric("Heat the oven to 400 degrees F") == "Heat the oven to 205°C")
        #expect(metric("preheat to 350°F (180°C)") == "preheat to 180°C")
        #expect(us("Bake at 180°C") == "Bake at 355°F")
    }

    @Test func leavesEverythingElseAlone() {
        #expect(metric("3 eggs") == "3 eggs")
        #expect(metric("a pinch of salt") == "a pinch of salt")
        #expect(metric("250 g flour") == "250 g flour")
        #expect(metric("2 garlic cloves") == "2 garlic cloves")
        #expect(UnitConversion.convert("1 lb beef", to: .original) == "1 lb beef")
    }
}

/// Two-step sign-in: the login body and the 401s the server answers a sign-in with (see API.md).
struct TwoStepSignInTests {
    private func json(_ body: LoginRequest) throws -> [String: String] {
        let data = try APIClient.encoder.encode(body)
        return try #require(try JSONSerialization.jsonObject(with: data) as? [String: String])
    }

    private func envelope(_ code: String, _ message: String = "Nope.") -> Data {
        Data(#"{"error":{"code":"\#(code)","message":"\#(message)"}}"#.utf8)
    }

    @Test func passwordOnlyBodyLeavesTheCodesOut() throws {
        let body = try json(LoginRequest(username: "chef", password: "pw"))
        #expect(body == ["username": "chef", "password": "pw", "device_name": "iOS app"])
    }

    @Test func bodyCarriesTheAuthenticatorCode() throws {
        let body = try json(LoginRequest(username: "chef", password: "pw", otp: "123 456"))
        #expect(body["otp"] == "123456")
        #expect(body["recovery_code"] == nil)
        #expect(body["device_name"] == "iOS app")
    }

    @Test func bodyCarriesTheRecoveryCodeAsTypedButTrimmed() throws {
        let body = try json(LoginRequest(username: "chef", password: "pw", recoveryCode: "  abcd-efgh \n"))
        #expect(body["recovery_code"] == "abcd-efgh")
        #expect(body["otp"] == nil)
        let blank = try json(LoginRequest(username: "chef", password: "pw", otp: "", recoveryCode: "   "))
        #expect(blank["otp"] == nil && blank["recovery_code"] == nil)
    }

    @Test func mfaRequiredReachesTheSignInScreen() {
        let error = APIClient.error(status: 401, body: envelope("mfa_required", "Enter your code."))
        guard case .server(401, "mfa_required", "Enter your code.") = error else {
            Issue.record("Expected mfa_required, got \(error)"); return
        }
        #expect(error.code == "mfa_required")
    }

    @Test func invalidCodeWrongPasswordAndRateLimitAreNotSignOuts() {
        #expect(APIClient.error(status: 401, body: envelope("invalid_mfa_code")).code == "invalid_mfa_code")
        #expect(APIClient.error(status: 401, body: envelope("invalid_credentials")).code == "invalid_credentials")
        #expect(APIClient.error(status: 429, body: envelope("rate_limited")).code == "rate_limited")
    }

    @Test func anyOther401MeansSignedOut() {
        // An expired or revoked token (password reset, two-step turned on): the app returns to sign-in.
        for body in [envelope("unauthorized"), envelope("token_expired"), Data()] {
            guard case .unauthorized = APIClient.error(status: 401, body: body) else {
                Issue.record("A plain 401 should sign out"); continue
            }
        }
    }

    @Test func userDecodesWithAndWithoutTheMfaFlag() throws {
        let on = try APIClient.decoder.decode(User.self, from: Data(#"{"id":1,"username":"chef","mfa_enabled":true}"#.utf8))
        #expect(on.mfaEnabled == true)
        let old = try APIClient.decoder.decode(User.self, from: Data(#"{"id":1,"username":"chef"}"#.utf8))
        #expect(old.mfaEnabled == nil)
    }
}

/// Managing two-step sign-in while signed in: the /me/mfa payloads, request bodies and the errors that must stay inline.
struct TwoStepSettingsTests {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try APIClient.decoder.decode(T.self, from: Data(json.utf8))
    }

    private func json(_ body: some Encodable) throws -> [String: String] {
        let data = try APIClient.encoder.encode(body)
        return try #require(try JSONSerialization.jsonObject(with: data) as? [String: String])
    }

    private func envelope(_ code: String, _ message: String = "Nope.") -> Data {
        Data(#"{"error":{"code":"\#(code)","message":"\#(message)"}}"#.utf8)
    }

    @Test func statusDecodesOnAndOff() throws {
        let on = try decode(MFAStatus.self, #"{"enabled":true,"enabled_at":"2026-11-30T01:02:03.123456+00:00","recovery_codes_left":7}"#)
        #expect(on.enabled && on.recoveryCodesLeft == 7)
        #expect(on.enabledAt != nil)
        let off = try decode(MFAStatus.self, #"{"enabled":false,"enabled_at":null,"recovery_codes_left":0}"#)
        #expect(!off.enabled && off.enabledAt == nil && off.recoveryCodesLeft == 0)
    }

    @Test func setupDecodesAndGroupsTheSecret() throws {
        let setup = try decode(MFASetup.self,
                               #"{"secret":"JBSWY3DPEHPK3PXPJBSWY3DPEH","otpauth_uri":"otpauth://totp/Spoonmate:chef?secret=JBSWY3DPEHPK3PXPJBSWY3DPEH&issuer=Spoonmate"}"#)
        #expect(setup.groupedSecret == "JBSW Y3DP EHPK 3PXP JBSW Y3DP EH")
        #expect(setup.url?.scheme == "otpauth")
        #expect(QRCode.image(for: setup.otpauthUri) != nil)
    }

    @Test func recoveryCodesDecodeWithAndWithoutTheUser() throws {
        let enabled = try decode(MFARecoveryCodes.self,
                                 #"{"recovery_codes":["abcd-efgh-jkmn","pqrs-tuvw-xyz2"],"user":{"id":1,"username":"chef","mfa_enabled":true}}"#)
        #expect(enabled.recoveryCodes == ["abcd-efgh-jkmn", "pqrs-tuvw-xyz2"])
        #expect(enabled.user?.mfaEnabled == true)
        let replaced = try decode(MFARecoveryCodes.self, #"{"recovery_codes":["abcd-efgh-jkmn"]}"#)
        #expect(replaced.recoveryCodes.count == 1 && replaced.user == nil)
    }

    @Test func requestBodiesNormaliseTheCode() throws {
        #expect(try json(MFAEnableRequest(code: " 123 456 ")) == ["code": "123456"])
        #expect(try json(MFAConfirmRequest(password: "pw", code: "123 456")) == ["password": "pw", "code": "123456"])
        // Turning off also takes a recovery code, sent as typed (the server ignores case, spaces and dashes).
        #expect(try json(MFAConfirmRequest(password: "pw", code: " ABCD-efgh-jkmn\n")) == ["password": "pw", "code": "ABCD-efgh-jkmn"])
    }

    @Test func adminSettingsLeaveRequireMfaOutUntilKnown() throws {
        let old = try decode(AdminSettings.self, #"{"site_name":"S","logo_url":"","public_show_author":false,"store_name":"","store_search_url":""}"#)
        #expect(old.requireAdminMfa == nil)
        let oldBody = try JSONSerialization.jsonObject(with: APIClient.encoder.encode(old)) as? [String: Any]
        #expect(oldBody?["require_admin_mfa"] == nil)   // an older server never gets the field
        var new = try decode(AdminSettings.self, #"{"site_name":"S","logo_url":"","public_show_author":false,"require_admin_mfa":false,"store_name":"","store_search_url":""}"#)
        #expect(new.requireAdminMfa == false)
        new.requireAdminMfa = true
        let body = try JSONSerialization.jsonObject(with: APIClient.encoder.encode(new)) as? [String: Any]
        #expect(body?["require_admin_mfa"] as? Bool == true)
    }

    @Test func adminResetBodySendsCodeOrPasswordNotBoth() throws {
        #expect(try json(AdminMFAResetRequest(adminUsesMFA: true, confirm: " 123 456 ")) == ["code": "123456"])
        #expect(try json(AdminMFAResetRequest(adminUsesMFA: false, confirm: "hunter2 pw")) == ["password": "hunter2 pw"])
    }

    @Test func adminUserListCarriesMfaAndPasswordFlags() throws {
        let list = try decode(ItemList<User>.self, #"""
        {"items":[{"id":2,"username":"sam","email":"","is_admin":false,"mfa_enabled":true,"must_change_password":true,"created_at":"2026-11-30T01:02:03+00:00"},
                  {"id":3,"username":"old"}]}
        """#)
        #expect(list.items[0].mfaEnabled == true && list.items[0].mustChangePassword == true)
        #expect(list.items[1].mfaEnabled == nil && list.items[1].mustChangePassword == nil)
    }

    @Test func loginAndMeCarryMustChangePassword() throws {
        let login = try decode(LoginResponse.self,
                               #"{"token":"t","user":{"id":1,"username":"chef","mfa_enabled":false,"must_change_password":true}}"#)
        #expect(login.user.mustChangePassword == true)
        let me = try decode(User.self, #"{"id":1,"username":"chef","must_change_password":false}"#)
        #expect(me.mustChangePassword == false)
    }

    @Test func signedInMfaErrorsStayInlineNotSignOuts() {
        for (status, code) in [(403, "invalid_mfa_code"), (403, "invalid_credentials"), (403, "mfa_enrolment_required"),
                               (422, "validation"), (429, "rate_limited"), (409, "conflict")] {
            let error = APIClient.error(status: status, body: envelope(code, "Try again."))
            guard case .server(status, code, "Try again.") = error else {
                Issue.record("\(status) \(code) should be a server error, got \(error)"); continue
            }
            #expect(error.localizedDescription == "Try again.")
        }
    }
}
