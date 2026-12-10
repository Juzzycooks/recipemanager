import Foundation
import Security

/// Where the app is signed in and its API token. One Keychain item holds both, so the Share extension (which
/// lists the same keychain access group in its entitlements) reads exactly what the app wrote.
struct Credentials: Codable, Sendable, Equatable {
    let server: String
    let token: String
}

enum CredentialStore {
    private static let service = "com.justinrahme.Spoonmate.credentials"

    static func read() -> Credentials? {
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess, let data = item as? Data else { return nil }
        return try? JSONDecoder().decode(Credentials.self, from: data)
    }

    @discardableResult
    static func write(_ credentials: Credentials) -> Bool {
        delete()
        guard let data = try? JSONEncoder().encode(credentials) else { return false }
        var query = base
        query[kSecValueData as String] = data
        query[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        return SecItemAdd(query as CFDictionary, nil) == errSecSuccess
    }

    static func delete() { SecItemDelete(base as CFDictionary) }

    // No explicit access group: items go to the first group in the target's entitlements, which is the shared one.
    private static var base: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: "credentials"]
    }
}

/// Requests for pictures. The server only hands a picture that no shared page shows to someone signed in, so a
/// picture on the signed-in server carries the API token, as API calls do. Links to any other site never get it.
enum ImageRequest {
    static func make(_ url: URL, credentials: Credentials? = CredentialStore.read()) -> URLRequest {
        var request = URLRequest(url: url, timeoutInterval: 30)
        if let credentials, let server = URL(string: credentials.server), sameOrigin(url, server) {
            request.setValue("Bearer \(credentials.token)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    /// Same scheme, host and port (a missing port counts as the scheme's default).
    static func sameOrigin(_ a: URL, _ b: URL) -> Bool {
        guard let schemeA = a.scheme?.lowercased(), let hostA = a.host?.lowercased(), !hostA.isEmpty else { return false }
        return schemeA == b.scheme?.lowercased() && hostA == b.host?.lowercased() && port(a) == port(b)
    }

    private static func port(_ url: URL) -> Int? {
        if let port = url.port { return port }
        switch url.scheme?.lowercased() {
        case "https": return 443
        case "http": return 80
        default: return nil
        }
    }
}
