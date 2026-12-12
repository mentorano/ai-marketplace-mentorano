package sample;

import java.util.List;

// CHECKSTYLE:OFF
public class Widget extends Base {
    private final Runnable onTap = () -> {
        if (ready) fire();
    };

    static {
        load();
    }

    public Widget(int size) {
        super(size);
    }

    public int clean(int a, int b) {
        return a + b;
    }

    int tooManyParams(int a, int b, int c, String... rest) {
        return a + b + c;
    }

    @SuppressWarnings("unchecked")
    int complexBranches(Integer x) {
        if (x == null || x < 0) {
            return 0;
        } else if (x > 10 && x < 100) {
            for (int i = 0; i < x; i++) {
                if (i % 2 == 0) log(i);
            }
        }
        int v = switch (x) {
            case 1, 2 -> 1;
            case 3 -> 2;
            default -> x > 5 ? 3 : 4;
        };
        try {
            v = v / 2;
        } catch (ArithmeticException e) {
            v = 0;
        }
        return v;
    }

    void legacy(List<Integer> items) {
        for (int i : items) {
            switch (i) {
                case 1:
                case 2:
                    break;
                default:
                    break;
            }
        }
        items.forEach(i -> use(i));
        new Thread() {
            public void run() {
                go();
            }
        };
    }

    interface Shape {
        double area();

        default double twice() {
            return 2 * area();
        }
    }

    record Point(int x, int y) {
        Point {
            if (x < 0) throw new IllegalArgumentException();
        }
    }
}
