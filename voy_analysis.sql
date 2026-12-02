/*Q3: calculate AVG second transaction revenue for web users only*/
/*get all paying users -> for each one find me its second transaction since he signed -> put an AVG() on all of these transactions*/
WITH ranked AS (
  SELECT *, t.REVENUE_VALUE, ROW_NUMBER() OVER (PARTITION BY t.USER_ID ORDER BY t.EVENT_DATE, t.TRANSACTION_ID) AS rn
  FROM TRANSACTIONS t  JOIN USERS u ON t.USER_ID = u.USER_ID /*inner joins transaction with users to get only paying users*/
  WHERE u.DEVICE_CATEGORY = 'web' 
)
SELECT AVG(REVENUE_VALUE) AS AVG_REVENUE_VALUE
FROM ranked
WHERE rn = 2;















WITH web_users AS (
SELECT T.USER_ID, REVENUE_VALUE, ROW_NUMBER() OVER(PARTITION BY T.USER_ID ORDER BY T.EVENT_DATE ASC) as rn
FROM TRANSACTIONS T INNER JOIN USERS U ON T.USER_ID = U.USER_ID
WHERE U.DEVICE_CATEGORY = 'web' /*fetching only web-users*/
)

SELECT AVG(REVENUE_VALUE)
FROM web_users
WHERE rn = 2 ;




WITH T1 AS (
SELECT T.REVENUE_VALUE, ROW_NUMBER() OVER(PARTITION BY T.USER_ID ORDER BY T.EVENT_DATE) AS 'RN'
FROM TRANSACTIONS T INNER JOIN USERS U ON T.USER_ID = U.USER_ID
WHERE U.DEVICE_CATEGORY = 'web'
)
SELECT ROUND(AVG(T1.REVENUE_VALUE),2)
FROM T1
WHERE RN = 2






WITH T1 AS (
SELECT REVENUE_VALUE, ROW_NUMBER() OVER(PARTITION BY T.USER_ID ORDER BY T.EVENT_DATE) AS 'RN'
FROM TRANSACTIONS T INNER JOIN USERS U ON T.USER_ID = U.USER_ID
WHERE U.DEVICE_CATEGORY = 'web'
)
SELECT AVG(REVENUE_VALUE)
FROM T1
WHERE RN = 2;






/*Q2: for each device category, calcualte CONV, ARPU, ARPPU*/


/*Algorithem: (1) make the USERS table have a total revnue for each user
              (2) GROUP BY the device type and calcualte the CONV, ARPU, ARPPU easly */
WITH ur AS ( /*this table gives total revenue for each paying user*/
  SELECT USER_ID, SUM(REVENUE_VALUE) AS rev
  FROM TRANSACTIONS
  WHERE REVENUE_VALUE > 0 /*why we need this? if someine in TRANSACTIONS table then he is paying.. which means revenue is greater then 0, no?*/
  GROUP BY USER_ID
)
SELECT u.DEVICE_CATEGORY, COUNT(ur.USER_ID) / COUNT(u.USER_ID) AS CVR, COALESCE(SUM(ur.rev), 0) / COUNT(u.USER_ID) AS ARPU, SUM(ur.rev) / COUNT(ur.USER_ID) AS ARPPU
FROM USERS u LEFT JOIN ur ON u.USER_ID = ur.USER_ID /*2) we wanna know the total revenue for each user*/
GROUP BY u.DEVICE_CATEGORY
ORDER BY CVR DESC;

/*why we need COALESCE? -> cuz if an entire category is NULL then aggregate functions will return null and not 0, so we wouldn't get 0 but NULL.
because the COALESCE is only in the `ARPU` -> cuz this 'ARPU' needs to return a value between 0 and infinity ->  maybe an entire category is NULL -> we will get NULl and not 0 for that category -> we want a number.

but on 'ARPPU' we don't have COALESCE -> cuz its ok for 'ARRPU' not to return a number -> cuz not all customers must pay -> its okay that we have not paying customers atall ->
we would expect a NULL.  
*/

























WITH tot_user_rev AS (
SELECT USER_ID, SUM(REVENUE_VALUE) as 'total_user_rev'
FROM TRANSACTIONS
WHERE REVENUE_VALUE > 0 
GROUP BY USER_ID
)
SELECT DEVICE_CATEGORY, COUNT(U.USER_ID)/COUNT(ur.USER_ID) as 'CVR', SUM(ur.total_user_rev)/COUNT(U.USER_ID) as 'ARPU', SUM(ur.total_user_rev)/COUNT(ur.USER_ID) as 'ARPPU'
FROM USERS U LEFT JOIN tot_user_rev ur ON U.USER_ID = ur.USER_ID
GROUP BY DEVICE_CATEGORY








SELECT REVENUE_TYPE FROM TRANSACTIONS GROUP BY REVENUE_TYPE;




/*Q1: for the first week from signup, what's the avg revenue size for transaction and avg revenue size for user, for each transaction medium? */


WITH rt AS (
  SELECT DISTINCT REVENUE_TYPE FROM TRANSACTIONS
),
fw AS (
  SELECT t.USER_ID, t.REVENUE_TYPE, t.REVENUE_VALUE
  FROM TRANSACTIONS t JOIN USERS u ON t.USER_ID = u.USER_ID
  WHERE DATEDIFF(t.EVENT_DATE, u.SIGNUP_DATE) BETWEEN 0 AND 6
)
SELECT rt.REVENUE_TYPE,
       COALESCE(AVG(fw.REVENUE_VALUE), 0) AS AVG_REVENUE_BY_TRANSACTION,
       COALESCE(SUM(fw.REVENUE_VALUE) / COUNT(DISTINCT fw.USER_ID), 0) AS AVG_REVENUE_BY_USER
FROM rt
LEFT JOIN fw ON rt.REVENUE_TYPE = fw.REVENUE_TYPE
GROUP BY rt.REVENUE_TYPE
ORDER BY AVG_REVENUE_BY_TRANSACTION DESC, AVG_REVENUE_BY_USER DESC;



