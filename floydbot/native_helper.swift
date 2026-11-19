import Foundation
import AppKit
import ApplicationServices
import CoreGraphics
import EventKit
import Contacts
import Vision
import PDFKit
import ScreenCaptureKit
import Speech
import ImageIO
import UniformTypeIdentifiers

func output(_ value: Any) {
    if let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]),
       let text = String(data: data, encoding: .utf8) {
        print(text)
    } else {
        print("{\"error\":\"Could not encode result\"}")
    }
}

func fail(_ message: String) -> Never {
    output(["error": message])
    exit(1)
}

func argument(_ index: Int) -> String {
    let args = CommandLine.arguments
    return index < args.count ? args[index] : ""
}

func jsonObject(_ text: String) -> [String: Any] {
    guard let data = text.data(using: .utf8),
          let value = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        fail("Expected a JSON object")
    }
    return value
}

func isoDate(_ value: Any?) -> Date? {
    guard let text = value as? String else { return nil }
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    if let date = formatter.date(from: text) { return date }
    formatter.formatOptions = [.withInternetDateTime]
    return formatter.date(from: text)
}

func dateText(_ date: Date?) -> String {
    guard let date = date else { return "" }
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime]
    return formatter.string(from: date)
}

func requestEvents(_ store: EKEventStore) {
    let semaphore = DispatchSemaphore(value: 0)
    if #available(macOS 14.0, *) {
        store.requestFullAccessToEvents { _, _ in semaphore.signal() }
    } else {
        store.requestAccess(to: .event) { _, _ in semaphore.signal() }
    }
    _ = semaphore.wait(timeout: .now() + 20)
}

func requestReminders(_ store: EKEventStore) {
    let semaphore = DispatchSemaphore(value: 0)
    if #available(macOS 14.0, *) {
        store.requestFullAccessToReminders { _, _ in semaphore.signal() }
    } else {
        store.requestAccess(to: .reminder) { _, _ in semaphore.signal() }
    }
    _ = semaphore.wait(timeout: .now() + 20)
}

func requestContacts() {
    let semaphore = DispatchSemaphore(value: 0)
    CNContactStore().requestAccess(for: .contacts) { _, _ in semaphore.signal() }
    _ = semaphore.wait(timeout: .now() + 20)
}

func focusedApplication() -> AXUIElement? {
    let system = AXUIElementCreateSystemWide()
    var value: CFTypeRef?
    let result = AXUIElementCopyAttributeValue(system, kAXFocusedApplicationAttribute as CFString, &value)
    guard result == .success, let app = value else { return nil }
    return (app as! AXUIElement)
}

func attribute(_ element: AXUIElement, _ name: CFString) -> Any? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, name, &value) == .success else { return nil }
    return value
}

func pointText(_ value: Any?) -> [String: Double] {
    guard let raw = value, CFGetTypeID(raw as CFTypeRef) == AXValueGetTypeID() else { return [:] }
    let value = raw as! AXValue
    var point = CGPoint.zero
    if AXValueGetType(value) == .cgPoint, AXValueGetValue(value, .cgPoint, &point) {
        return ["x": point.x, "y": point.y]
    }
    var size = CGSize.zero
    if AXValueGetType(value) == .cgSize, AXValueGetValue(value, .cgSize, &size) {
        return ["width": size.width, "height": size.height]
    }
    return [:]
}

func keyCode(_ key: String) -> CGKeyCode? {
    let map: [String: CGKeyCode] = [
        "return": 36, "enter": 36, "tab": 48, "space": 49, "escape": 53, "esc": 53,
        "delete": 51, "backspace": 51, "forwarddelete": 117,
        "left": 123, "right": 124, "down": 125, "up": 126,
        "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
        "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
        "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
        "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
        "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
        "`": 50
    ]
    return map[key.lowercased()]
}

func postKey(_ key: String, flags: CGEventFlags) -> Bool {
    guard let code = keyCode(key) else { return false }
    guard let down = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: true),
          let up = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: false) else { return false }
    down.flags = flags; up.flags = flags
    down.post(tap: .cghidEventTap); up.post(tap: .cghidEventTap)
    return true
}

switch argument(1) {
case "permissions":
    output(["accessibility": AXIsProcessTrusted(),
            "screen_recording": CGPreflightScreenCaptureAccess(),
            "platform": ProcessInfo.processInfo.operatingSystemVersionString])

case "apps":
    let apps = NSWorkspace.shared.runningApplications.filter { !$0.isTerminated }.map { app -> [String: Any] in
        ["name": app.localizedName ?? "", "bundle_id": app.bundleIdentifier ?? "",
         "pid": app.processIdentifier, "active": app.isActive]
    }
    output(["apps": apps])

case "state":
    guard let app = focusedApplication() else { fail("Accessibility permission is required to read the focused app.") }
    var result: [String: Any] = [:]
    result["name"] = attribute(app, kAXTitleAttribute as CFString) as? String ?? ""
    result["role"] = attribute(app, kAXRoleAttribute as CFString) as? String ?? ""
    if let window = attribute(app, kAXFocusedWindowAttribute as CFString) {
        let element = window as! AXUIElement
        result["window"] = attribute(element, kAXTitleAttribute as CFString) as? String ?? ""
        result["position"] = pointText(attribute(element, kAXPositionAttribute as CFString))
        result["size"] = pointText(attribute(element, kAXSizeAttribute as CFString))
        result["role"] = attribute(element, kAXRoleAttribute as CFString) as? String ?? result["role"] ?? ""
    }
    output(result)

case "click":
    let payload = jsonObject(argument(2))
    let x = (payload["x"] as? NSNumber)?.doubleValue ?? 0
    let y = (payload["y"] as? NSNumber)?.doubleValue ?? 0
    let count = max(1, (payload["count"] as? NSNumber)?.intValue ?? 1)
    for index in 0..<count {
        guard let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
                                 mouseCursorPosition: CGPoint(x: x, y: y), mouseButton: .left),
              let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp,
                               mouseCursorPosition: CGPoint(x: x, y: y), mouseButton: .left) else { fail("Could not create click events") }
        down.setIntegerValueField(.mouseEventClickState, value: Int64(index + 1))
        up.setIntegerValueField(.mouseEventClickState, value: Int64(index + 1))
        down.post(tap: .cghidEventTap); up.post(tap: .cghidEventTap)
        usleep(60000)
    }
    output(["clicked": ["x": x, "y": y], "count": count])

case "type":
    let text = argument(2)
    guard !text.isEmpty else { fail("Text is empty") }
    for scalar in text.unicodeScalars {
        var value = UniChar(scalar.value)
        guard let down = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true),
              let up = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: false) else { fail("Could not create keyboard events") }
        down.keyboardSetUnicodeString(stringLength: 1, unicodeString: &value)
        up.keyboardSetUnicodeString(stringLength: 1, unicodeString: &value)
        down.post(tap: .cghidEventTap); up.post(tap: .cghidEventTap)
        usleep(1500)
    }
    output(["typed": text.count])

case "key":
    let payload = jsonObject(argument(2))
    let key = payload["key"] as? String ?? ""
    var flags: CGEventFlags = []
    for modifier in (payload["modifiers"] as? [String]) ?? [] {
        switch modifier.lowercased() {
        case "cmd", "command": flags.insert(.maskCommand)
        case "ctrl", "control": flags.insert(.maskControl)
        case "alt", "option": flags.insert(.maskAlternate)
        case "shift": flags.insert(.maskShift)
        default: break
        }
    }
    guard postKey(key, flags: flags) else { fail("Unknown key: \(key)") }
    output(["key": key, "modifiers": (payload["modifiers"] as? [String]) ?? []])

case "scroll":
    let payload = jsonObject(argument(2))
    let dy = Int32((payload["dy"] as? NSNumber)?.intValue ?? 0)
    let dx = Int32((payload["dx"] as? NSNumber)?.intValue ?? 0)
    guard let event = CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0) else {
        fail("Could not create scroll event")
    }
    event.post(tap: .cghidEventTap)
    output(["scrolled": ["dx": dx, "dy": dy]])

case "calendar-list":
    let store = EKEventStore(); requestEvents(store)
    let payload = argument(2).isEmpty ? [:] : jsonObject(argument(2))
    let start = isoDate(payload["start"]) ?? Calendar.current.startOfDay(for: Date())
    let end = isoDate(payload["end"]) ?? Calendar.current.date(byAdding: .day, value: 7, to: start)!
    let predicate = store.predicateForEvents(withStart: start, end: end, calendars: nil)
    let events = store.events(matching: predicate).prefix(100).map { event -> [String: Any] in
        ["id": event.eventIdentifier ?? "", "title": event.title ?? "", "start": dateText(event.startDate),
         "end": dateText(event.endDate), "calendar": event.calendar.title, "notes": event.notes ?? "",
         "location": event.location ?? "", "all_day": event.isAllDay]
    }
    output(["events": Array(events)])

case "calendar-create":
    let payload = jsonObject(argument(2))
    let store = EKEventStore(); requestEvents(store)
    guard let calendar = store.defaultCalendarForNewEvents else { fail("No writable calendar is available.") }
    guard let start = isoDate(payload["start"]) else { fail("A start time is required.") }
    let event = EKEvent(eventStore: store)
    event.calendar = calendar
    event.title = payload["title"] as? String ?? "Untitled"
    event.startDate = start
    event.endDate = isoDate(payload["end"]) ?? start.addingTimeInterval(3600)
    event.notes = payload["notes"] as? String ?? ""
    event.location = payload["location"] as? String ?? ""
    do { try store.save(event, span: .thisEvent, commit: true) } catch { fail("Calendar refused the event: \(error.localizedDescription)") }
    output(["id": event.eventIdentifier ?? "", "title": event.title ?? "", "start": dateText(event.startDate)])

case "reminders-list":
    let store = EKEventStore(); requestReminders(store)
    let semaphore = DispatchSemaphore(value: 0)
    var result: [[String: Any]] = []
    store.fetchReminders(matching: store.predicateForReminders(in: nil)) { reminders in
        result = (reminders ?? []).prefix(200).map { reminder in
            ["id": reminder.calendarItemIdentifier, "title": reminder.title ?? "",
             "completed": reminder.isCompleted, "due": dateText(reminder.dueDateComponents?.date),
             "notes": reminder.notes ?? ""]
        }
        semaphore.signal()
    }
    _ = semaphore.wait(timeout: .now() + 20)
    output(["reminders": result])

case "reminders-create":
    let payload = jsonObject(argument(2))
    let store = EKEventStore(); requestReminders(store)
    guard let calendar = store.defaultCalendarForNewReminders() else { fail("No writable reminders list is available.") }
    let reminder = EKReminder(eventStore: store)
    reminder.calendar = calendar
    reminder.title = payload["title"] as? String ?? "Untitled"
    reminder.notes = payload["notes"] as? String ?? ""
    if let due = isoDate(payload["due"]) {
        reminder.dueDateComponents = Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: due)
    }
    do { try store.save(reminder, commit: true) } catch { fail("Reminders refused the item: \(error.localizedDescription)") }
    output(["id": reminder.calendarItemIdentifier, "title": reminder.title ?? ""])

case "contacts-search":
    let query = argument(2)
    requestContacts()
    let store = CNContactStore()
    let keys: [CNKeyDescriptor] = [CNContactGivenNameKey as CNKeyDescriptor, CNContactFamilyNameKey as CNKeyDescriptor,
                                   CNContactOrganizationNameKey as CNKeyDescriptor, CNContactEmailAddressesKey as CNKeyDescriptor,
                                   CNContactPhoneNumbersKey as CNKeyDescriptor, CNContactIdentifierKey as CNKeyDescriptor]
    let predicate = query.isEmpty ? CNContact.predicateForContactsInContainer(withIdentifier: store.defaultContainerIdentifier())
        : CNContact.predicateForContacts(matchingName: query)
    do {
        let contacts = try store.unifiedContacts(matching: predicate, keysToFetch: keys).prefix(50).map { contact -> [String: Any] in
            let emails = contact.emailAddresses.map { $0.value as String }
            let phones = contact.phoneNumbers.map { $0.value.stringValue }
            return ["id": contact.identifier,
                    "name": [contact.givenName, contact.familyName].filter { !$0.isEmpty }.joined(separator: " "),
                    "organization": contact.organizationName, "emails": emails, "phones": phones]
        }
        output(["contacts": Array(contacts)])
    } catch { fail("Contacts: \(error.localizedDescription)") }

case "ocr":
    let path = argument(2)
    guard let image = NSImage(contentsOfFile: path),
          let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else { fail("Could not read the image.") }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    let handler = VNImageRequestHandler(cgImage: cg)
    do { try handler.perform([request]) } catch { fail("OCR failed: \(error.localizedDescription)") }
    let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    print(lines.joined(separator: "\n"))

case "pdftext":
    let path = argument(2)
    guard let document = PDFDocument(url: URL(fileURLWithPath: path)) else { fail("Could not read the PDF.") }
    var pages: [String] = []
    for index in 0..<min(document.pageCount, 200) {
        if let text = document.page(at: index)?.string { pages.append(text) }
    }
    print(pages.joined(separator: "\n\n"))

case "request-accessibility":
    let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
    let accessibility = AXIsProcessTrustedWithOptions(options)
    let screen = CGRequestScreenCaptureAccess()
    output(["accessibility": accessibility, "screen_recording": screen,
            "note": "If macOS opened System Settings, enable FloydBot Native there."])

case "capture":
    let target = argument(2)
    guard !target.isEmpty else { fail("A destination path is required.") }
    if #available(macOS 14.0, *) {
        let semaphore = DispatchSemaphore(value: 0)
        final class Outcome: @unchecked Sendable { var error: String? = nil }
        let outcome = Outcome()
        Task {
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
                guard let display = content.displays.first else { throw NSError(domain: "FloydBotNative", code: 1, userInfo: [NSLocalizedDescriptionKey: "No display is available."]) }
                let filter = SCContentFilter(display: display, excludingWindows: [])
                let configuration = SCStreamConfiguration()
                configuration.width = Int(display.width)
                configuration.height = Int(display.height)
                configuration.showsCursor = true
                let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: configuration)
                let url = URL(fileURLWithPath: target)
                guard let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil) else {
                    throw NSError(domain: "FloydBotNative", code: 2, userInfo: [NSLocalizedDescriptionKey: "Could not create the image file."])
                }
                CGImageDestinationAddImage(destination, image, nil)
                if !CGImageDestinationFinalize(destination) {
                    throw NSError(domain: "FloydBotNative", code: 3, userInfo: [NSLocalizedDescriptionKey: "Could not finish the image file."])
                }
            } catch { outcome.error = error.localizedDescription }
            semaphore.signal()
        }
        _ = semaphore.wait(timeout: .now() + 30)
        if let error = outcome.error { fail(error) }
        output(["path": target, "framework": "ScreenCaptureKit"])
    } else {
        fail("ScreenCaptureKit capture requires macOS 14 or newer.")
    }

case "speech":
    let source = argument(2)
    guard FileManager.default.fileExists(atPath: source) else { fail("Audio file not found.") }
    let authorization = DispatchSemaphore(value: 0)
    SFSpeechRecognizer.requestAuthorization { _ in authorization.signal() }
    _ = authorization.wait(timeout: .now() + 20)
    guard SFSpeechRecognizer.authorizationStatus() == .authorized else { fail("Speech recognition permission was not granted.") }
    guard let recognizer = SFSpeechRecognizer(), recognizer.isAvailable else { fail("Speech recognition is unavailable.") }
    let request = SFSpeechURLRecognitionRequest(url: URL(fileURLWithPath: source))
    request.shouldReportPartialResults = false
    let finished = DispatchSemaphore(value: 0)
    final class SpeechOutcome: @unchecked Sendable { var text = ""; var error: String? = nil }
    let speech = SpeechOutcome()
    recognizer.recognitionTask(with: request) { result, error in
        if let result = result, result.isFinal { speech.text = result.bestTranscription.formattedString; finished.signal() }
        else if let error = error { speech.error = error.localizedDescription; finished.signal() }
    }
    _ = finished.wait(timeout: .now() + 120)
    if let error = speech.error, speech.text.isEmpty { fail(error) }
    print(speech.text)

default:
    fail("Unknown command. Use permissions, apps, state, click, type, key, scroll, calendar-list, calendar-create, reminders-list, reminders-create, contacts-search, ocr, or pdftext.")
}
