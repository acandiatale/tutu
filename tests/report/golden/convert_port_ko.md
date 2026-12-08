### 프레임워크를 쓰던 클래스를 옮겨 쓴 결과

옛 프레임워크를 써서 결과 프로젝트에 넣지 못했던 클래스 8개 가운데 3개를 LLM이 프레임워크 없이 다시 작성해 넣었습니다. 이와 함께 옮길 수 있게 된 클래스 2개도 넣었습니다. 이 클래스들의 Bean 정의 4개도 다시 넣었습니다. 이렇게 넣은 상태로 최종 빌드가 성공했습니다.

**애플리케이션은 시작해 보지 않았습니다.** 빌드가 성공했다는 것은 컴파일이 된다는 뜻이고, 원래와 똑같이 동작한다는 뜻은 아닙니다. 아래 목록의 클래스는 모두 동작을 확인해 주세요. 클래스마다 적은 LLM의 가정은 LLM이 스스로 적은 내용이고 sbmig가 확인한 사실이 아닙니다. 옛 프레임워크가 해 주던 일을 어떻게 가정했는지 원본과 비교해 봐 주세요.

**동작 확인 필요**

LLM이 다시 작성한 클래스입니다.

- `com.example.shop.web.OrderInterceptor`
  - 결과 파일: `shopApp-boot/src/main/java/com/example/shop/web/OrderInterceptor.java`
  - 함께 만든 파일: `shopApp-boot/src/main/java/com/example/shop/web/OrderContext.java`, `shopApp-boot/src/main/java/com/example/shop/web/OrderHeaders.java`
  - 다시 넣은 Bean: `orderInterceptor`
  - **직접 등록 필요**: 옛 프레임워크가 직접 호출하던 클래스입니다. 다시 작성했지만 아무 곳에도 등록하지 않았으니, 이 일이 필요하면 직접 등록해 주세요. LLM의 설명: The framework registered this class as a request interceptor; nothing registers it now.
  - LLM이 밝힌 가정:
    - The framework called preHandle before every order request; the rewrite keeps the same check.
    - Session attribute names are the ones the framework used.
- `com.example.shop.service.PriceService`
  - 결과 파일: `shopApp-boot/src/main/java/com/example/shop/service/PriceService.java`
  - 다시 넣은 Bean: `priceService`, `priceCache`
  - LLM이 밝힌 가정:
    - Rounding is half-up, as the framework's money helper did.
- `com.example.shop.util.FwDateUtil`
  - 결과 파일: `shopApp-boot/src/main/java/com/example/shop/util/FwDateUtil.java`
  - LLM이 밝힌 가정: 없음

옛 프레임워크를 직접 쓰지는 않았지만, 결과에 없던 클래스를 쓰고 있어서 함께 남았던 클래스입니다. 위 클래스를 결과에 넣으면서 이 클래스들도 넣을 수 있게 되었습니다.

- `com.example.shop.web.FwAwareReporter`
  - 결과 파일: `shopApp-boot/src/main/java/com/example/shop/web/FwAwareReporter.java`
  - 넣은 방법: 원본 그대로 옮겼습니다.
  - 다시 넣은 Bean: `fwAwareReporter`
- `com.example.shop.batch.ReportJob`
  - 결과 파일: `shopApp-boot/src/main/java/com/example/shop/batch/ReportJob.java`
  - 넣은 방법: 결과에 넣은 뒤 컴파일 오류가 나서 LLM이 컴파일되도록 고쳤습니다. LLM이 손댄 클래스이니 동작도 확인해 주세요.

옮겨 쓰지 못해 결과 프로젝트에 넣지 않은 클래스는 5개입니다. 이유별로 묶었습니다.

**LLM이 옮겨 쓸 수 없다고 답한 클래스 (1개)**

프레임워크 없이는 같은 동작을 지킬 수 없다고 LLM이 판단했습니다. 클래스마다 LLM이 밝힌 이유를 적었습니다.

- `com.example.shop.web.FwSessionFilter` (LLM이 밝힌 이유: The class depends on the framework's transaction context, which has no equivalent without it.)

**옮겨 쓰지 못한 클래스를 쓰는 클래스 (2개)**

이 클래스가 쓰는 다른 클래스를 옮겨 쓰지 못해 함께 남겼습니다. 그 클래스를 먼저 옮기면 이 클래스도 옮길 수 있습니다.

- `com.example.shop.web.SessionAudit` (먼저 옮겨야 하는 클래스: `com.example.shop.web.FwSessionFilter`)
- `com.example.shop.web.SessionReport` (먼저 옮겨야 하는 클래스: `com.example.shop.web.FwSessionFilter`)

**빌드를 통과하지 못한 클래스 (1개)**

다시 작성한 코드를 넣고 빌드했더니 컴파일 오류가 나서 뺐습니다.

- `com.example.shop.service.TaxService`

**파일이 커서 맡기지 않은 클래스 (1개)**

원본 파일이 너무 커서 LLM에 맡기지 않았습니다.

- `com.example.shop.legacy.HugeScreen`

