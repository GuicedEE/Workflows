// SPDX-License-Identifier: Apache-2.0
package example;

import org.junit.Test;
import static org.junit.Assert.assertEquals;

public class CounterTest {
    @Test
    public void increments() {
        assertEquals(2, Counter.increment(1));
    }
}
