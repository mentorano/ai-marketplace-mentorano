package sample

import kotlin.math.max

// ktlint-disable max-line-length
class Widget(val size: Int) {
    init {
        require(size > 0)
    }

    constructor(text: String) : this(text.length)

    val label: String
        get() = if (size > 1) "many" else "one"

    var count: Int = 0
        set(value) {
            field = max(value, 0)
        }

    fun clean(a: Int, b: Int): Int {
        return a + b
    }

    fun tooManyParams(a: Int, b: Int, c: Int, d: Int) = a + b + c + d

    @Suppress("ComplexMethod")
    fun complexBranches(x: Int?): Int {
        val v = x ?: return 0
        if (v > 10 && v < 100) {
            for (i in 0 until v) {
                if (i % 2 == 0) println(i)
            }
        } else if (v < 0 || v == 5) {
            return -1
        }
        return when (v) {
            1, 2 -> 1
            3 -> 2
            else -> try { v / 2 } catch (e: ArithmeticException) { 0 }
        }
    }

    companion object {
        fun create() = Widget(1)
    }
}

fun Int.doubled(): Int = this * 2

fun outer(items: List<Int>): List<Int> {
    fun inner(n: Int) = n + 1
    return items.map { inner(it) }.filter { it > 0 }
}

val adder = { a: Int, b: Int -> a + b }

val config by lazy {
    mapOf("a" to 1)
}

interface Shape {
    fun area(): Double
}
