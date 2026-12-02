<%@ page contentType="text/html; charset=UTF-8" %>
<%@ taglib uri="http://struts.apache.org/tags-html" prefix="html" %>
<%@ taglib uri="http://struts.apache.org/tags-bean" prefix="bean" %>
<html:html>
<head><title><bean:message key="notice.title"/></title></head>
<body>
  <h1><bean:message key="notice.title"/>: <bean:write name="board"/></h1>
  <html:link page="/index.jsp">back</html:link>
</body>
</html:html>
