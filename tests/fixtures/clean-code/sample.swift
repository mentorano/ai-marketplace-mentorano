import Foundation

// swiftlint:disable type_body_length
struct Widget {
    let size: Int

    init(size: Int) {
        self.size = size
    }

    init?(text: String) {
        guard !text.isEmpty else { return nil }
        self.init(size: text.count)
    }

    var label: String {
        size > 1 ? "many" : "one"
    }

    var count: Int {
        get { size }
        set(newCount) { print(newCount) }
    }

    var tracked: Int = 0 {
        didSet { print(tracked) }
    }

    subscript(index: Int) -> Int {
        index * size
    }

    func clean(_ a: Int, b: Int) -> Int {
        a + b
    }

    func tooManyParams(_ a: Int, _ b: Int, _ c: Int, _ d: Int) -> Int { a + b + c + d }

    func complexBranches(_ x: Int?) -> Int {
        guard let v = x, v != 0 else { return 0 } // swiftlint:disable:this line_length
        if v > 10 && v < 100 {
            for i in 0..<v where i % 2 == 0 {
                if i > 50 { print(i) }
            }
        } else if v < 0 || v == 5 {
            return -1
        }
        switch v {
        case 1, 2: return 1
        case 3: return x ?? 2
        default:
            do { return try compute(v) } catch { return 0 }
        }
    }
}

extension Int {
    func doubled() -> Int { self * 2 }
}

func outer(_ items: [Int]) -> [Int] {
    func inner(_ n: Int) -> Int { n + 1 }
    return items.map { inner($0) }.filter { $0 > 0 }
}

let adder = { (a: Int, b: Int) -> Int in a + b }

protocol Shape {
    func area() -> Double
}
