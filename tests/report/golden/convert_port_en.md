### Classes rewritten from the framework

`convert.port`: the LLM rewrote 3 of the 8 classes left for using the framework (7 asked, 9 LLM calls) and 2 more classes came into `shopApp-boot` with them; 4 bean definitions were put back (1 bean file written). The planned final builds passed on this tree (2 port builds, commit `9f8e7d6c5b4a`).

**The application was not started.** Check the behaviour of every class listed here: a passing build shows that a class compiles and keeps the members its bean definitions name, not that it behaves like the framework-backed class. The assumptions are the LLM's own statements, not findings of sbmig.

Rewritten by the LLM (3 in this report):

- `com.example.shop.web.OrderInterceptor`: `shopApp-boot/src/main/java/com/example/shop/web/OrderInterceptor.java`
  - helper files: `shopApp-boot/src/main/java/com/example/shop/web/OrderContext.java`, `shopApp-boot/src/main/java/com/example/shop/web/OrderHeaders.java`
  - beans put back: `orderInterceptor`
  - not registered (the LLM's note on what the framework called and nobody calls now; the class is rewritten, not registered): The framework registered this class as a request interceptor; nothing registers it now.
  - assumptions (the LLM's own statements, not checked by sbmig):
    - The framework called preHandle before every order request; the rewrite keeps the same check.
    - Session attribute names are the ones the framework used.
- `com.example.shop.service.PriceService`: `shopApp-boot/src/main/java/com/example/shop/service/PriceService.java`
  - beans put back: `priceService`, `priceCache`
  - assumptions (the LLM's own statements, not checked by sbmig):
    - Rounding is half-up, as the framework's money helper did.
- `com.example.shop.util.FwDateUtil`: `shopApp-boot/src/main/java/com/example/shop/util/FwDateUtil.java`
  - assumptions: none stated by the LLM

Came in with them: classes that did not use the framework themselves but were left out with the classes above and could come in once those were rewritten (2 in this report):

- `com.example.shop.web.FwAwareReporter`: `shopApp-boot/src/main/java/com/example/shop/web/FwAwareReporter.java`, as it was
  - beans put back: `fwAwareReporter`
- `com.example.shop.batch.ReportJob`: `shopApp-boot/src/main/java/com/example/shop/batch/ReportJob.java`, edited by the LLM because it did not compile once it came in: check its behaviour too

Not ported (5), by `why`:

- `blocked` (1): the LLM answered that the class cannot be rewritten without the framework (its reason per class)
  - `com.example.shop.web.FwSessionFilter`: the LLM's reason: The class depends on the framework's transaction context, which has no equivalent without it.
- `needs-left-class` (2): refers to a class that was not ported (note = that class), so it was not asked or dropped
  - `com.example.shop.web.SessionAudit`: needs `com.example.shop.web.FwSessionFilter`
  - `com.example.shop.web.SessionReport`: needs `com.example.shop.web.FwSessionFilter`
- `build-failed` (1): did not compile in the port build, with no ask left
  - `com.example.shop.service.TaxService`
- `not-asked-size` (1): not asked: the source is larger than `convert.port_max_source_kb`
  - `com.example.shop.legacy.HugeScreen`

