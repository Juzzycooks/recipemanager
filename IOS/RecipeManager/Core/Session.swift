import Foundation
import Observation

/// The body of `POST /auth/login`, snake_cased by `APIClient.encoder`. Empty or nil codes are left out.
/// The 6-digit code keeps only its digits; a recovery code is sent as typed, trimmed (the server ignores dashes and spaces).
struct LoginRequest: Encodable, Sendable {
    let username: String
    let password: String
    var deviceName = "iOS app"
    var otp: String?
    var recoveryCode: String?

    init(username: String, password: String, otp: String? = nil, recoveryCode: String? = nil) {
        self.username = username
        self.password = password
        let digits = otp.map { String($0.filter { $0.isASCII && $0.isNumber }) }
        self.otp = digits?.isEmpty == false ? digits : nil
        let recovery = recoveryCode?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.recoveryCode = recovery?.isEmpty == false ? recovery : nil
    }
}

/// Who is signed in, and the client to talk to the server with. Injected into the environment.
@MainActor @Observable
final class Session {
    private(set) var user: User?
    private(set) var baseURL: URL?
    private var token: String?
    private(set) var isRestoring = false

    /// Bumped whenever recipes change so the shelf reloads (create, edit, delete, undo).
    private(set) var dataVersion = 0
    private let defaults = UserDefaults.standard
    private static let serverKey = "serverURL"

    var isSignedIn: Bool { user != nil }
    /// A server and token are saved (true before `/me` has answered at launch; what App Intents check).
    var hasCredentials: Bool { baseURL != nil && token != nil }
    var lastServer: String { defaults.string(forKey: Self.serverKey) ?? "" }

    init() {
        if let saved = CredentialStore.read(), let url = URL(string: saved.server) {
            baseURL = url
            token = saved.token
            isRestoring = true
            Task { await restore() }
        }
    }

    var client: APIClient? {
        guard let baseURL else { return nil }
        return APIClient(baseURL: baseURL, token: token, cache: OfflineStore.shared)
    }

    /// Runs a request; a 401 signs the user out (token revoked elsewhere).
    func run<T: Sendable>(_ operation: @Sendable (APIClient) async throws -> T) async throws -> T {
        guard let client else { throw APIError.unauthorized }
        do { return try await operation(client) }
        catch APIError.unauthorized {
            signOutLocally()
            throw APIError.unauthorized
        }
    }

    func recipesChanged() { dataVersion += 1 }

    /// Brings back a deleted recipe (the server keeps it for 24 hours); the Undo after a delete.
    func restoreDeleted(token: String) async {
        _ = try? await run { client in
            let _: RecipeDetail = try await client.send("POST", "/recipes/restore/\(token)")
        }
        recipesChanged()
    }

    /// Re-reads the signed-in user (after changing the email, for example).
    func refreshUser() async {
        if let fresh: User = try? await run({ try await $0.get("/me") }) { user = fresh }
    }

    /// Two-step sign-in was turned on or off from this device; `refreshUser()` confirms it with the server.
    func setMFAEnabled(_ on: Bool) { user?.mfaEnabled = on }

    /// The password was just changed from this device, so the server has cleared `must_change_password`.
    func passwordChanged() { user?.mustChangePassword = false }

    func imageURL(_ path: String) -> URL? { client?.resolve(path) }

    // MARK: Sign in / out

    nonisolated static func normalise(server: String) -> URL? {
        var text = server.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") { text = "https://" + text }
        while text.hasSuffix("/") { text.removeLast() }
        guard let url = URL(string: text), url.host() != nil else { return nil }
        return url
    }

    /// Signs in. With two-step sign-in on, a try without a code fails with `mfa_required`; the sign-in screen keeps the
    /// password in memory and calls again with `otp` or `recoveryCode`. Nothing here stores the password.
    func signIn(server: String, username: String, password: String, otp: String? = nil, recoveryCode: String? = nil) async throws {
        guard let url = Self.normalise(server: server) else { throw APIError.invalidServer }
        let anonymous = APIClient(baseURL: url, token: nil)
        let body = LoginRequest(username: username, password: password, otp: otp, recoveryCode: recoveryCode)
        let response: LoginResponse = try await anonymous.send("POST", "/auth/login", body: body)
        CredentialStore.write(Credentials(server: url.absoluteString, token: response.token))
        defaults.set(url.absoluteString, forKey: Self.serverKey)   // only to prefill the sign-in screen next time
        await OfflineStore.shared.clear()                          // never show a previous account's data
        Outbox.shared.clear()
        WidgetBridge.clear()
        baseURL = url
        token = response.token
        user = response.user
        _ = try? await client?.get("/me") as User?                 // saved now so the app can start offline later
        watchConnectivity()
        Task { await refreshUnitTable() }
    }

    /// Fetches the ingredient table for cup and ounce conversion; UnitConversion keeps the last copy for offline use.
    func refreshUnitTable() async {
        if let table: UnitIngredients = try? await client?.get("/units") { UnitConversion.use(table) }
    }

    func signOut() async {
        if let client { try? await client.send("POST", "/auth/logout") }
        signOutLocally()
    }

    private func signOutLocally() {
        CredentialStore.delete()
        token = nil
        user = nil
        Task { await OfflineStore.shared.clear() }
        URLCache.shared.removeAllCachedResponses()
        Outbox.shared.clear()
        WidgetBridge.clear()                                       // widgets show "Sign in" instead of the old plan and list
    }

    /// The server deleted this account: forget everything on this phone too.
    func accountDeleted() { signOutLocally() }

    // MARK: Offline

    /// Sends the request; if there's no connection, queues `op` to replay later and applies it to the local copy.
    /// Returns nil when queued (the caller keeps its optimistic state).
    func runOrQueue<T: Sendable>(_ op: OutboxOp, _ request: @Sendable (APIClient) async throws -> T) async throws -> T? {
        do { return try await run(request) }
        catch let error as APIError where error.isOffline {
            Outbox.shared.enqueue(op)
            await OfflineStore.shared.apply(op)
            return nil
        }
    }

    /// Wires reconnect handling: probe the server while offline, and on reconnect send queued changes and refresh.
    func watchConnectivity() {
        Connectivity.shared.probe = { [weak self] in await self?.client?.ping() ?? false }
    }

    private func restore() async {
        defer { isRestoring = false }
        guard let client else { return }
        do { user = try await client.get("/me") }
        catch APIError.unauthorized { signOutLocally() }
        catch {
            // Server unreachable (or erroring): open with the account saved last time and carry on offline;
            // the connectivity probe brings it back. Only a never-synced install has to wait on the retry screen.
            if let url = client.url("/me"), let saved = await OfflineStore.shared.cached(for: url),
               let cached: User = try? client.decode(saved) {
                user = cached
                Connectivity.shared.setReachable(false)
            } else {
                user = nil
                offlineRestore = true
            }
        }
        watchConnectivity()
        Task { await refreshUnitTable() }
    }

    /// True when the token is kept but the server couldn't be reached at launch.
    private(set) var offlineRestore = false

    func retryRestore() async {
        isRestoring = true
        offlineRestore = false
        await restore()
    }
}
